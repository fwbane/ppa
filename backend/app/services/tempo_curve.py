"""Expected note onsets from a smooth curve through the player's own timing.

"Late" should mean late against the player's own pulse. Each onset group (a
chord, or a single note) is compared with a local curve fitted through the
groups around it, leaving the group itself out so it cannot excuse its own
error. Gradual tempo changes are followed by the curve and are therefore not
errors; what is left over is unevenness.

Stops are different from rubato: where the player pauses or goes back, the
curve is cut and restarted, so one stop does not smear over its neighbours.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean, median, pstdev

import numpy as np

from app.schemas.note import NoteEvent
from app.services.smoothing import HALF_WINDOW, MIN_POINTS, smooth_leave_one_out

# A gap is a stop when it exceeds the local tempo's prediction by this much.
_PAUSE_MIN_EXCESS_MS = 600.0
_PAUSE_MIN_FACTOR = 2.0
# A chord spread at least this wide was rolled rather than struck unevenly.
_ROLL_MIN_NOTES = 3
_ROLL_MIN_SPREAD_MS = 100.0


@dataclass(frozen=True)
class TempoCurve:
    # Both keyed by practice note index.
    expected_onset: dict[int, float]
    timing_error: dict[int, float]
    pause_count: int
    # Spread of the smoothed tempo relative to its mean: how much the player
    # bends the tempo, as opposed to how unevenly they play.
    tempo_variation_percent: float
    # Practice ms per reference ms around each note.
    local_tempo: dict[int, float]
    # How much shorter the step from the previous onset was than the local
    # tempo calls for, as a share of that step: positive = hurried, negative =
    # dragged. Absent where there is no previous onset to step from (the start,
    # or right after a stop).
    step_deviation: dict[int, float]


@dataclass(frozen=True)
class _Group:
    ref_onset: float
    members: tuple[tuple[int, float], ...]  # (practice index, onset)

    @property
    def onset(self) -> float:
        return median(onset for _, onset in self.members)

    @property
    def rolled(self) -> bool:
        onsets = [onset for _, onset in self.members]
        return len(onsets) >= _ROLL_MIN_NOTES and max(onsets) - min(onsets) >= _ROLL_MIN_SPREAD_MS


def fit_tempo_curve(
    ordered_alignment_pairs: list[tuple[int, int]],
    practice_notes: list[NoteEvent],
    reference_notes: list[NoteEvent],
    onset_overrides: dict[int, float] | None = None,
    chord_window_ms: float = 15.0,
) -> TempoCurve:
    """Fit the curve to pairs sorted by reference onset.

    ``onset_overrides`` replaces a practice note's onset, e.g. with the first
    attack of the trill it belongs to.
    """
    overrides = onset_overrides or {}
    groups = _onset_groups(ordered_alignment_pairs, practice_notes, reference_notes, overrides, chord_window_ms)
    sections = _split_at_pauses(groups)

    expected: dict[int, float] = {}
    errors: dict[int, float] = {}
    local_tempo: dict[int, float] = {}
    step_deviation: dict[int, float] = {}
    slopes: list[float] = []
    usual_tempo = _usual_tempo(groups)
    for section in sections:
        fitted, section_slopes = _fit_section(section)
        slopes.extend(slope for slope in section_slopes if slope > 0)
        tempi = [slope if slope > 0 else usual_tempo for slope in section_slopes] or [usual_tempo] * len(section)
        previous: float | None = None
        for position, (group, target, tempo) in enumerate(zip(section, fitted, tempi)):
            onsets = [onset for _, onset in group.members]
            # A roll is on time if the beat falls anywhere inside it.
            arrival = min(max(target, min(onsets)), max(onsets)) if group.rolled else group.onset
            deviation = None
            if section_slopes and previous is not None:
                ref_step = group.ref_onset - section[position - 1].ref_onset
                expected_step = ref_step * (tempo + tempi[position - 1]) / 2.0
                deviation = 1.0 - (arrival - previous) / expected_step
            previous = arrival
            for practice_idx, onset in group.members:
                expected[practice_idx] = target
                errors[practice_idx] = (arrival if group.rolled else onset) - target
                local_tempo[practice_idx] = tempo
                if deviation is not None:
                    step_deviation[practice_idx] = deviation

    variation = 100.0 * pstdev(slopes) / fmean(slopes) if len(slopes) > 1 and fmean(slopes) > 0 else 0.0
    return TempoCurve(
        expected_onset=expected,
        timing_error=errors,
        pause_count=max(len(sections) - 1, 0),
        tempo_variation_percent=variation,
        local_tempo=local_tempo,
        step_deviation=step_deviation,
    )


def _usual_tempo(groups: list[_Group]) -> float:
    slopes = [(b.onset - a.onset) / (b.ref_onset - a.ref_onset) for a, b in zip(groups, groups[1:])]
    positive = [slope for slope in slopes if slope > 0]
    return median(positive) if positive else 1.0


def _onset_groups(pairs, practice_notes, reference_notes, overrides, chord_window_ms) -> list[_Group]:
    grouped: list[tuple[float, list[tuple[int, float]]]] = []
    for practice_idx, ref_idx in pairs:
        ref_onset = reference_notes[ref_idx].onset
        member = (practice_idx, overrides.get(practice_idx, practice_notes[practice_idx].onset))
        if grouped and ref_onset - grouped[-1][0] < chord_window_ms:
            grouped[-1][1].append(member)
        else:
            grouped.append((ref_onset, [member]))
    return [_Group(ref_onset, tuple(members)) for ref_onset, members in grouped]


def _split_at_pauses(groups: list[_Group]) -> list[list[_Group]]:
    if len(groups) < 2:
        return [groups] if groups else []
    ref_steps = [b.ref_onset - a.ref_onset for a, b in zip(groups, groups[1:])]
    steps = [b.onset - a.onset for a, b in zip(groups, groups[1:])]
    slopes = [step / ref_step for step, ref_step in zip(steps, ref_steps)]

    sections = [[groups[0]]]
    for idx, group in enumerate(groups[1:]):
        nearby = slopes[max(0, idx - HALF_WINDOW) : idx] + slopes[idx + 1 : idx + 1 + HALF_WINDOW]
        predicted = max(median(nearby), 0.0) * ref_steps[idx] if nearby else steps[idx]
        if steps[idx] - predicted > _PAUSE_MIN_EXCESS_MS and steps[idx] > _PAUSE_MIN_FACTOR * predicted:
            sections.append([])
        sections[-1].append(group)
    return sections


def _fit_section(section: list[_Group]) -> tuple[list[float], list[float]]:
    """Expected onset per group and the smoothed tempo there (empty if too short to fit)."""
    y = np.array([group.onset for group in section])
    if len(section) < MIN_POINTS:
        return y.tolist(), []
    x = np.array([group.ref_onset for group in section])
    fitted, slopes = smooth_leave_one_out(x, y, max_degree=2, noise_floor=5.0)
    return fitted.tolist(), slopes.tolist()
