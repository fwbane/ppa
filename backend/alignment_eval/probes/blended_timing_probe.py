"""Probe: print the actual measure-anchored vs. blended timing values for each
synthetic scenario in ``timing_error_blend_plan.md``.

``tests/test_timing_error_blend.py`` proves the candidate blend
(``alignment_eval.blended_timing``) matches its hand-derived formulas, but a
green pytest run only shows pass/fail -- it doesn't show the numbers. This
probe rebuilds the same 11 fixtures and prints a per-note table (measure
error, blended error at a few `w` values) so the actual behavior can be read
and compared directly, not just trusted.

Run: uv run --extra dev python alignment_eval/probes/blended_timing_probe.py
Optional: --w 0.25 0.5 0.75 to change which blend weights are printed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from alignment_eval.blended_timing import compute_blended_expected_start_times  # noqa: E402
from app.schemas.note import NoteEvent  # noqa: E402
from app.services.metrics import compute_tempo_ratios_for_pairs  # noqa: E402


def _note(pitch: int, onset: float, duration: float = 200.0, velocity: int = 90) -> NoteEvent:
    return NoteEvent(note_id=f"n-{pitch}-{onset}", pitch=pitch, onset=onset, duration=duration, velocity=velocity)


def _identity_pairs(n: int) -> list[tuple[int, int]]:
    return [(i, i) for i in range(n)]


def _scenario_uneven_arpeggio():
    p, r, num_cycles = 900.0, 900.0, 4
    reference, practice = [], []
    for m in range(num_cycles):
        reference += [_note(60, m * r), _note(64, m * r + r / 3.0), _note(67, m * r + 2.0 * r / 3.0)]
        practice += [_note(60, m * p), _note(64, m * p + 0.3 * p), _note(67, m * p + 0.58 * p)]
    return (
        "1. C-major arpeggio, uneven subdivision (C/E/G per cycle, cycles 1-3 only shown -- "
        "cycle 0 uses the bootstrap ratio)",
        reference,
        practice,
        _identity_pairs(len(reference)),
        {"measure_starts_ms": [m * r for m in range(num_cycles + 1)]},
    )


def _scenario_e_g_f_g():
    step, e_amt, n_groups = 300.0, 40.0, 3
    reference, practice = [_note(60, 0.0)], [_note(60, 0.0)]
    for k in range(n_groups):
        base = step + 4 * step * k
        reference += [_note(64, base), _note(67, base + step), _note(65, base + 2 * step), _note(67, base + 3 * step)]
        practice += [
            _note(64, base),
            _note(67, base + step),
            _note(65, base + 2 * step - e_amt),
            _note(67, base + 3 * step),
        ]
    return (
        "2. e g f g x3, F consistently early by 40ms",
        reference,
        practice,
        _identity_pairs(len(reference)),
        {"measure_starts_ms": [0.0, step]},
    )


def _scenario_thumb_crossover():
    step, e1, e2 = 300.0, 30.0, 60.0
    group_sizes = [3, 4, 3, 4]
    reference = [_note(60, 0.0)]
    onset = step
    group_start_positions = []
    for size in group_sizes:
        group_start_positions.append(len(reference))
        for _ in range(size):
            reference.append(_note(64, onset))
            onset += step
    practice = [_note(n.pitch, n.onset) for n in reference]
    for i in range(len(group_sizes) - 1):
        last_of_group = group_start_positions[i] + group_sizes[i] - 1
        first_of_next = group_start_positions[i + 1]
        practice[last_of_group] = _note(reference[last_of_group].pitch, reference[last_of_group].onset - e1)
        practice[first_of_next] = _note(reference[first_of_next].pitch, reference[first_of_next].onset + e2)
    return (
        "3. Thumb-crossover groups (3,4,3,4): last-of-group rushed 30ms, first-of-next delayed 60ms",
        reference,
        practice,
        _identity_pairs(len(reference)),
        {"measure_starts_ms": [0.0, step]},
    )


def _scenario_isolated_glitch():
    step, e_amt, glitch_pos = 300.0, 50.0, 5
    reference = [_note(60, 0.0)] + [_note(64 + i, step * (i + 1)) for i in range(10)]
    practice = [_note(n.pitch, n.onset) for n in reference]
    practice[glitch_pos] = _note(reference[glitch_pos].pitch, reference[glitch_pos].onset - e_amt)
    return (
        "4. Isolated one-off glitch (note 5 early by 50ms, no repetition)",
        reference,
        practice,
        _identity_pairs(len(reference)),
        {"measure_starts_ms": [0.0, step]},
    )


def _scenario_smooth_drift():
    step, drift_per_note, n_notes = 300.0, 10.0, 6
    reference = [_note(60, 0.0)] + [_note(64, step * (i + 1)) for i in range(n_notes)]
    practice = [_note(60, 0.0)] + [_note(64, step * (i + 1) - drift_per_note * i) for i in range(n_notes)]
    return (
        "5. Smooth within-measure accelerando (10ms/note growing drift)",
        reference,
        practice,
        _identity_pairs(len(reference)),
        {"measure_starts_ms": [0.0, step]},
    )


def _scenario_missed_note():
    step = 300.0
    reference = [_note(60 + i, step * i) for i in range(5)]
    practice = [_note(60, 0.0), _note(61, step), _note(63, 3 * step), _note(64, 4 * step)]
    pairs = [(0, 0), (1, 1), (2, 3), (3, 4)]
    return (
        "8. Missed reference note (index 2 never played)",
        reference,
        practice,
        pairs,
        {"measure_starts_ms": [0.0, step]},
    )


def _scenario_thinned_trill():
    lh_step, trill_e = 800.0, 25.0
    reference, practice, pairs = [], [], []

    def add(pitch, onset, practice_onset=None):
        ref_idx = len(reference)
        reference.append(_note(int(pitch), onset))
        if practice_onset is not None:
            practice.append(_note(int(pitch), practice_onset))
            pairs.append((len(practice) - 1, ref_idx))

    lh_onsets = [0.0, lh_step, 2 * lh_step]
    add(60, lh_onsets[0], lh_onsets[0])
    for group, lh_start in enumerate(lh_onsets[:-1]):
        pitches = [76, 74, 76, 74, 76, 74]
        for j in range(1, 7):
            onset = lh_start + j * (lh_step / 7.0)
            if j in (2, 4):
                add(pitches[j - 1], onset, None)
            elif j == 6:
                add(pitches[j - 1], onset, onset - trill_e)
            else:
                add(pitches[j - 1], onset, onset)
        add(60, lh_onsets[group + 1], lh_onsets[group + 1])
    return (
        "10. RH trill thinned (6 written, 4 played) against a perfectly-timed LH; "
        "last surviving trill note early by 25ms",
        reference,
        practice,
        pairs,
        {"measure_starts_ms": [0.0, 10_000.0]},
    )


def _scenario_late_downbeat():
    step, e_anchor = 900.0, 50.0
    reference = [_note(60, 0.0), _note(61, step / 2.0)]
    practice = [_note(60, 0.0), _note(61, step / 2.0)]
    reference += [_note(64, step), _note(65, step + step / 3.0), _note(67, step + 2 * step / 3.0)]
    practice += [_note(64, step + e_anchor), _note(65, step + step / 3.0), _note(67, step + 2 * step / 3.0)]
    return (
        "11. Late downbeat (measure's own anchor note, 50ms late); rest of the measure exact",
        reference,
        practice,
        _identity_pairs(len(reference)),
        {"measure_starts_ms": [0.0, step]},
    )


SCENARIOS = [
    _scenario_uneven_arpeggio,
    _scenario_e_g_f_g,
    _scenario_thumb_crossover,
    _scenario_isolated_glitch,
    _scenario_smooth_drift,
    _scenario_missed_note,
    _scenario_thinned_trill,
    _scenario_late_downbeat,
]


def _print_scenario(builder, weights: list[float]) -> None:
    name, reference, practice, pairs, timing_metadata = builder()
    print("=" * 100)
    print(name)
    print("=" * 100)

    ratios = compute_tempo_ratios_for_pairs(pairs, practice, reference)
    per_w = {}
    measure_by_idx = {}
    for w in weights:
        blended, measure, prev, w_used = compute_blended_expected_start_times(
            pairs, practice, reference, ratios, w, reference_timing_metadata=timing_metadata
        )
        per_w[w] = blended
        measure_by_idx = measure

    header = f"{'pos':>4} {'pitch':>5} {'ref_onset':>10} {'practice':>10} {'measure_err':>12}"
    for w in weights:
        header += f" {'blend(w=' + str(w) + ')':>16}"
    print(header)

    for position, (practice_idx, reference_idx) in enumerate(pairs):
        ref_note = reference[reference_idx]
        prac_note = practice[practice_idx]
        measure_err = prac_note.onset - measure_by_idx.get(practice_idx, prac_note.onset)
        row = (
            f"{position:>4} {ref_note.pitch:>5} {ref_note.onset:>10.2f} {prac_note.onset:>10.2f} {measure_err:>12.3f}"
        )
        for w in weights:
            blended_err = prac_note.onset - per_w[w].get(practice_idx, prac_note.onset)
            row += f" {blended_err:>16.3f}"
        print(row)
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--w", type=float, nargs="+", default=[0.25, 0.5, 0.75])
    args = parser.parse_args()

    for builder in SCENARIOS:
        _print_scenario(builder, args.w)


if __name__ == "__main__":
    main()
