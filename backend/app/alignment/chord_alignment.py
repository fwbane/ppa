"""Generic affine-gap local (Smith-Waterman/Gotoh) sequence alignment.

This module has no knowledge of notes or MIDI: it aligns two sequences of
hashable, set-like items using a caller-supplied distance function. Local
alignment gives free start/end endpoints for free (the best path can start
and end anywhere), and affine gaps mean a run of skipped items costs one
gap-open plus cheap gap-extends rather than many stacked mismatches.

This is a textbook O(n*m) Gotoh implementation using plain Python loops.
It is not vectorized: the affine-gap recurrence has a sequential dependency
along each row that numpy cannot remove, and at the sequence lengths this
app deals with (hundreds to low thousands of chord-events), a plain nested
loop is both fast enough and far easier to verify against the algorithm's
textbook definition than a partially-vectorized hybrid. Revisit with
banding or a compiled inner loop only if profiling on real data shows this
is a bottleneck.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")

NEG_INF = float("-inf")

# Traceback codes for the main (match/mismatch) matrix.
_STOP = 0
_DIAG = 1
_FROM_E = 2
_FROM_F = 3

# Traceback codes for the gap matrices: did this gap just open, or extend?
_GAP_OPEN = 0
_GAP_EXTEND = 1


@dataclass(frozen=True)
class LocalAlignmentMatch:
    """One local alignment between a query and a series."""

    score: float
    query_range: tuple[int, int]
    series_range: tuple[int, int]
    pairs: tuple[tuple[int, int], ...]


def chord_distance(a: frozenset, b: frozenset) -> float:
    """Jaccard distance between two pitch sets: 1 - |A∩B| / |A∪B|."""
    if not a and not b:
        return 0.0
    union = a | b
    if not union:
        return 0.0
    return 1.0 - (len(a & b) / len(union))


def local_align(
    query: Sequence[T],
    series: Sequence[T],
    *,
    distance_fn: Callable[[T, T], float],
    gap_open: float,
    gap_extend: float,
    match_bonus: float = 1.0,
    mismatch_penalty: float = 1.0,
    series_mask: Sequence[bool] | None = None,
) -> LocalAlignmentMatch | None:
    """Return the single best local alignment, or None if nothing scores above 0.

    ``series_mask[j] is False`` treats ``series[j]`` as unmatchable (used by
    ``top_k_matches`` to exclude series positions already claimed by an
    earlier match) without removing it from the sequence, so it can still
    sit inside a gap.
    """
    n, m = len(query), len(series)
    if n == 0 or m == 0:
        return None
    if series_mask is None:
        series_mask = [True] * m

    # score(a, b) is linear in similarity: +match_bonus at similarity=1,
    # -mismatch_penalty at similarity=0.
    scale = match_bonus + mismatch_penalty

    h = [[0.0] * (m + 1) for _ in range(n + 1)]
    e = [[NEG_INF] * (m + 1) for _ in range(n + 1)]
    f = [[NEG_INF] * (m + 1) for _ in range(n + 1)]
    ptr_h = [[_STOP] * (m + 1) for _ in range(n + 1)]
    ptr_e = [[_GAP_OPEN] * (m + 1) for _ in range(n + 1)]
    ptr_f = [[_GAP_OPEN] * (m + 1) for _ in range(n + 1)]

    best_score = 0.0
    best_i, best_j = 0, 0

    for i in range(1, n + 1):
        query_item = query[i - 1]
        h_prev_row = h[i - 1]
        f_prev_row = f[i - 1]
        h_row = h[i]
        e_row = e[i]
        f_row = f[i]
        ptr_h_row = ptr_h[i]
        ptr_e_row = ptr_e[i]
        ptr_f_row = ptr_f[i]

        for j in range(1, m + 1):
            f_open = h_prev_row[j] - gap_open
            f_extend = f_prev_row[j] - gap_extend
            if f_open >= f_extend:
                f_row[j] = f_open
                ptr_f_row[j] = _GAP_OPEN
            else:
                f_row[j] = f_extend
                ptr_f_row[j] = _GAP_EXTEND

            e_open = h_row[j - 1] - gap_open
            e_extend = e_row[j - 1] - gap_extend
            if e_open >= e_extend:
                e_row[j] = e_open
                ptr_e_row[j] = _GAP_OPEN
            else:
                e_row[j] = e_extend
                ptr_e_row[j] = _GAP_EXTEND

            if series_mask[j - 1]:
                similarity = 1.0 - distance_fn(query_item, series[j - 1])
            else:
                similarity = 0.0
            diag_score = h_prev_row[j - 1] + (similarity * scale - mismatch_penalty)

            best = 0.0
            ptr = _STOP
            if diag_score > best:
                best, ptr = diag_score, _DIAG
            if e_row[j] > best:
                best, ptr = e_row[j], _FROM_E
            if f_row[j] > best:
                best, ptr = f_row[j], _FROM_F
            h_row[j] = best
            ptr_h_row[j] = ptr

            if best > best_score:
                best_score = best
                best_i, best_j = i, j

    if best_score <= 0.0:
        return None

    pairs, query_span, series_span = _traceback(
        h=h, ptr_h=ptr_h, ptr_e=ptr_e, ptr_f=ptr_f, start_i=best_i, start_j=best_j
    )
    return LocalAlignmentMatch(
        score=best_score,
        query_range=query_span,
        series_range=series_span,
        pairs=tuple(pairs),
    )


def glocal_align(
    query: Sequence[T],
    series: Sequence[T],
    *,
    distance_fn: Callable[[T, T], float],
    gap_open: float,
    gap_extend: float,
    match_bonus: float = 1.0,
    mismatch_penalty: float = 1.0,
) -> LocalAlignmentMatch | None:
    """Fitting ("glocal") alignment: the query is spanned start-to-end; the
    series has a free start and free end (need not be fully consumed).

    Unlike ``local_align``'s Smith-Waterman, the interior is never reset to
    zero -- once the alignment has a start, a bad patch in the middle costs
    a bounded affine gap rather than giving the DP a "restart here" option,
    so a local alignment can no longer silently truncate at a bad patch and
    discard genuinely-matching material after it (see
    SEMIGLOBAL_SPEC.md). Used by ``fine_align`` only; ``coarse_align`` keeps
    ``local_align`` for finding/bounding candidate segments in the first
    place, where "restart anywhere" is the desired behavior.
    """
    n, m = len(query), len(series)
    if n == 0 or m == 0:
        return None

    scale = match_bonus + mismatch_penalty

    h = [[0.0] * (m + 1) for _ in range(n + 1)]
    e = [[NEG_INF] * (m + 1) for _ in range(n + 1)]
    f = [[NEG_INF] * (m + 1) for _ in range(n + 1)]
    ptr_h = [[_STOP] * (m + 1) for _ in range(n + 1)]
    ptr_e = [[_GAP_OPEN] * (m + 1) for _ in range(n + 1)]
    ptr_f = [[_GAP_OPEN] * (m + 1) for _ in range(n + 1)]

    # Row 0 is free (query hasn't started yet, series may be at any
    # position at zero cost). Column 0 for i>0 is real, gap-priced cost:
    # explaining i query items with zero series items consumed so far.
    for i in range(1, n + 1):
        h[i][0] = -gap_open - gap_extend * (i - 1)
        f[i][0] = h[i][0]
        ptr_h[i][0] = _FROM_F
        ptr_f[i][0] = _GAP_OPEN if i == 1 else _GAP_EXTEND

    for i in range(1, n + 1):
        query_item = query[i - 1]
        h_prev_row = h[i - 1]
        f_prev_row = f[i - 1]
        h_row = h[i]
        e_row = e[i]
        f_row = f[i]
        ptr_h_row = ptr_h[i]
        ptr_e_row = ptr_e[i]
        ptr_f_row = ptr_f[i]

        for j in range(1, m + 1):
            f_open = h_prev_row[j] - gap_open
            f_extend = f_prev_row[j] - gap_extend
            if f_open >= f_extend:
                f_row[j] = f_open
                ptr_f_row[j] = _GAP_OPEN
            else:
                f_row[j] = f_extend
                ptr_f_row[j] = _GAP_EXTEND

            e_open = h_row[j - 1] - gap_open
            e_extend = e_row[j - 1] - gap_extend
            if e_open >= e_extend:
                e_row[j] = e_open
                ptr_e_row[j] = _GAP_OPEN
            else:
                e_row[j] = e_extend
                ptr_e_row[j] = _GAP_EXTEND

            similarity = 1.0 - distance_fn(query_item, series[j - 1])
            diag_score = h_prev_row[j - 1] + (similarity * scale - mismatch_penalty)

            # No zero alternative here -- unlike local_align, the path can
            # never "restart"; every cell must be reached via a real match
            # or gap continuation from what came before.
            if diag_score >= e_row[j] and diag_score >= f_row[j]:
                best, ptr = diag_score, _DIAG
            elif e_row[j] >= f_row[j]:
                best, ptr = e_row[j], _FROM_E
            else:
                best, ptr = f_row[j], _FROM_F
            h_row[j] = best
            ptr_h_row[j] = ptr

    # Free end: the query must be fully consumed (row n), but the series
    # may end anywhere -- pick whichever series position best explains the
    # whole query.
    best_score = NEG_INF
    best_j = 0
    for j in range(0, m + 1):
        if h[n][j] > best_score:
            best_score = h[n][j]
            best_j = j

    if best_score <= 0.0:
        return None

    pairs, query_span, series_span = _traceback_glocal(
        h=h, ptr_h=ptr_h, ptr_e=ptr_e, ptr_f=ptr_f, start_i=n, start_j=best_j
    )
    return LocalAlignmentMatch(
        score=best_score,
        query_range=query_span,
        series_range=series_span,
        pairs=tuple(pairs),
    )


def match_query_length(match: LocalAlignmentMatch) -> int:
    """Number of query items spanned by a match (inclusive range)."""
    return match.query_range[1] - match.query_range[0] + 1


def meets_average_score(match: LocalAlignmentMatch, *, min_average_score: float, match_bonus: float) -> bool:
    """Check a match's score per query item spanned, not its raw total score.

    A match's raw score scales with how much of the query it covers, so
    comparing it against a threshold sized for the *entire* query
    unfairly penalizes a genuinely good match over a shorter span (e.g. a
    manually-selected practice segment covering only part of a reference).
    Normalizing by the match's own query span makes the threshold
    meaningful regardless of how much of the query it happens to cover.
    """
    query_length = match_query_length(match)
    return match.score >= min_average_score * match_bonus * query_length


def top_k_matches(
    query: Sequence[T],
    series: Sequence[T],
    *,
    distance_fn: Callable[[T, T], float],
    gap_open: float,
    gap_extend: float,
    match_bonus: float = 1.0,
    mismatch_penalty: float = 1.0,
    k: int = 8,
    min_average_score: float = 0.0,
    min_query_length: int = 1,
) -> list[LocalAlignmentMatch]:
    """Extract up to ``k`` non-overlapping local alignments.

    ``min_average_score`` is a per-query-item threshold (score divided by
    the matched span's own length), not a raw score -- see
    ``meets_average_score``. ``min_query_length`` additionally rejects
    matches spanning too few query items, since a length-normalized
    threshold alone can let a tiny, incidentally well-matching span
    through.

    Each accepted match's series range is masked out before searching for
    the next one, so repeated/restarted material in ``series`` (e.g. a
    student replaying the same passage) can each be found as a separate
    match against the same query.
    """
    mask = [True] * len(series)
    matches: list[LocalAlignmentMatch] = []
    for _ in range(max(0, k)):
        match = local_align(
            query,
            series,
            distance_fn=distance_fn,
            gap_open=gap_open,
            gap_extend=gap_extend,
            match_bonus=match_bonus,
            mismatch_penalty=mismatch_penalty,
            series_mask=mask,
        )
        if match is None:
            break
        if match_query_length(match) < min_query_length:
            break
        if not meets_average_score(match, min_average_score=min_average_score, match_bonus=match_bonus):
            break
        matches.append(match)
        start, end = match.series_range
        for j in range(start, end + 1):
            mask[j] = False
    return matches


def interpolate_time_map(
    pairs: Sequence[tuple[int, int]],
    query_onsets: Sequence[float],
    series_onsets: Sequence[float],
) -> dict[int, float]:
    """Map every query index spanned by an alignment path to a series time.

    Matched query indices use their paired series onset directly; query
    indices that fell inside a gap (an unmatched/skipped item) get a series
    time linearly interpolated between the nearest matched anchors on
    either side.
    """
    if not pairs:
        return {}

    mapped: dict[int, float] = {query_idx: series_onsets[series_idx] for query_idx, series_idx in pairs}
    anchor_positions = [query_idx for query_idx, _ in pairs]
    first_idx, last_idx = anchor_positions[0], anchor_positions[-1]

    for query_idx in range(first_idx, last_idx + 1):
        if query_idx in mapped:
            continue
        pos = bisect_left(anchor_positions, query_idx)
        prev_query_idx, prev_series_idx = pairs[pos - 1]
        next_query_idx, next_series_idx = pairs[pos]
        span = query_onsets[next_query_idx] - query_onsets[prev_query_idx]
        if span <= 0:
            mapped[query_idx] = series_onsets[prev_series_idx]
            continue
        ratio = (query_onsets[query_idx] - query_onsets[prev_query_idx]) / span
        mapped[query_idx] = series_onsets[prev_series_idx] + ratio * (
            series_onsets[next_series_idx] - series_onsets[prev_series_idx]
        )
    return mapped


def _traceback(
    *,
    h: list[list[float]],
    ptr_h: list[list[int]],
    ptr_e: list[list[int]],
    ptr_f: list[list[int]],
    start_i: int,
    start_j: int,
) -> tuple[list[tuple[int, int]], tuple[int, int], tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    i, j = start_i, start_j
    end_i, end_j = i, j
    state = "H"
    while True:
        if state == "H":
            if h[i][j] <= 0.0:
                break
            ptr = ptr_h[i][j]
            if ptr == _DIAG:
                pairs.append((i - 1, j - 1))
                i, j = i - 1, j - 1
            elif ptr == _FROM_E:
                state = "E"
            else:
                state = "F"
        elif state == "E":
            opened = ptr_e[i][j] == _GAP_OPEN
            j -= 1
            if opened:
                state = "H"
        else:  # state == "F"
            opened = ptr_f[i][j] == _GAP_OPEN
            i -= 1
            if opened:
                state = "H"

    pairs.reverse()
    query_span = (i, end_i - 1)
    series_span = (j, end_j - 1)
    return pairs, query_span, series_span


def _traceback_glocal(
    *,
    h: list[list[float]],
    ptr_h: list[list[int]],
    ptr_e: list[list[int]],
    ptr_f: list[list[int]],
    start_i: int,
    start_j: int,
) -> tuple[list[tuple[int, int]], tuple[int, int], tuple[int, int]]:
    """Same state machine as ``_traceback``, but stops at the free-start
    boundary (``i == 0``) instead of ``h[i][j] <= 0`` -- ``glocal_align``
    has no zero-floor to stop at."""
    pairs: list[tuple[int, int]] = []
    i, j = start_i, start_j
    end_i, end_j = i, j
    state = "H"
    while True:
        if state == "H":
            if i == 0:
                break
            ptr = ptr_h[i][j]
            if ptr == _DIAG:
                pairs.append((i - 1, j - 1))
                i, j = i - 1, j - 1
            elif ptr == _FROM_E:
                state = "E"
            else:
                state = "F"
        elif state == "E":
            opened = ptr_e[i][j] == _GAP_OPEN
            j -= 1
            if opened:
                state = "H"
        else:  # state == "F"
            opened = ptr_f[i][j] == _GAP_OPEN
            i -= 1
            if opened:
                state = "H"

    pairs.reverse()
    query_span = (i, end_i - 1)
    series_span = (j, end_j - 1)
    return pairs, query_span, series_span
