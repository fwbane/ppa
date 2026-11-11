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
textbook definition than a partially-vectorized hybrid. Banding or a
compiled inner loop are the next options if this becomes a bottleneck again.

Two cheap savings are applied without changing any result: distances are
looked up in a per-call table built once per distinct (query, series) item
pair, and the DP keeps only two rows of scores plus one packed byte of
traceback pointers per cell.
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

# The three pointer matrices are packed into one byte per DP cell (one
# ``bytearray`` per row): bits 0-1 hold the main-matrix code above, bit 2 is
# set when the E (series-gap) pointer is _GAP_EXTEND, bit 3 likewise for F.
_H_PTR_MASK = 0b0011
_E_EXTEND_BIT = 0b0100
_F_EXTEND_BIT = 0b1000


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


def _intern(items: Sequence[T]) -> tuple[list[int], list[T]]:
    """Give each distinct item a small integer id, in first-seen order."""
    id_of: dict[T, int] = {}
    distinct: list[T] = []
    ids: list[int] = []
    for item in items:
        item_id = id_of.get(item)
        if item_id is None:
            item_id = len(distinct)
            id_of[item] = item_id
            distinct.append(item)
        ids.append(item_id)
    return ids, distinct


def _score_table(
    query: Sequence[T],
    series: Sequence[T],
    *,
    distance_fn: Callable[[T, T], float],
    match_bonus: float,
    mismatch_penalty: float,
) -> tuple[list[list[float]], list[int], list[int], int]:
    """Precompute the diagonal score of every distinct (query, series) pair.

    ``distance_fn`` is called once per distinct pair instead of once per DP
    cell (the sequences repeat a small set of chords many times). This
    assumes items are hashable, equal items have equal distances, and
    ``distance_fn`` is pure; it may also be called for pairs that only occur
    at masked positions. The table
    entry is computed with exactly the expression the DP used per cell,
    ``(1.0 - distance) * scale - mismatch_penalty``, so results are
    bit-identical. Column ``masked_id`` (one past the last distinct series
    item) holds the score for a masked, unmatchable series position
    (similarity 0.0).
    """
    # score(a, b) is linear in similarity: +match_bonus at similarity=1,
    # -mismatch_penalty at similarity=0.
    scale = match_bonus + mismatch_penalty
    query_ids, distinct_query = _intern(query)
    series_ids, distinct_series = _intern(series)
    masked_score = 0.0 * scale - mismatch_penalty
    table = [
        [(1.0 - distance_fn(query_item, series_item)) * scale - mismatch_penalty for series_item in distinct_series]
        + [masked_score]
        for query_item in distinct_query
    ]
    return table, query_ids, series_ids, len(distinct_series)


def _apply_mask(series_ids: list[int], series_mask: Sequence[bool] | None, masked_id: int) -> list[int]:
    if series_mask is None:
        return series_ids
    return [series_id if series_mask[j] else masked_id for j, series_id in enumerate(series_ids)]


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
    table, query_ids, series_ids, masked_id = _score_table(
        query, series, distance_fn=distance_fn, match_bonus=match_bonus, mismatch_penalty=mismatch_penalty
    )
    return _local_align_ids(
        query_ids,
        _apply_mask(series_ids, series_mask, masked_id),
        table,
        gap_open=gap_open,
        gap_extend=gap_extend,
    )


def _local_align_ids(
    query_ids: Sequence[int],
    series_ids: Sequence[int],
    table: Sequence[Sequence[float]],
    *,
    gap_open: float,
    gap_extend: float,
) -> LocalAlignmentMatch | None:
    """Smith-Waterman/Gotoh over interned ids; see ``_score_table``.

    Only two rows of ``h``/``f`` are kept (``e`` and the left/diagonal ``h``
    values are scalars), plus one packed pointer ``bytearray`` per row for
    the traceback.
    """
    m = len(series_ids)
    h_prev = [0.0] * (m + 1)
    h_cur = [0.0] * (m + 1)
    f_prev = [NEG_INF] * (m + 1)
    f_cur = [NEG_INF] * (m + 1)
    # Row 0 (and column 0 of every row): ptr_h=_STOP, ptr_e=ptr_f=_GAP_OPEN.
    ptr_rows: list[bytearray] = [bytearray(m + 1)]

    best_score = 0.0
    best_i, best_j = 0, 0

    for i, query_id in enumerate(query_ids, 1):
        score_row = table[query_id]
        ptr_row = bytearray(m + 1)
        h_left = 0.0  # h[i][j - 1]; column 0 is 0 in local alignment
        h_diag = 0.0  # h[i - 1][j - 1]
        e_left = NEG_INF  # e[i][j - 1]

        for j, series_id in enumerate(series_ids, 1):
            h_up = h_prev[j]
            f_open = h_up - gap_open
            f_extend = f_prev[j] - gap_extend
            if f_open >= f_extend:
                f_val = f_open
                code = 0
            else:
                f_val = f_extend
                code = _F_EXTEND_BIT
            f_cur[j] = f_val

            e_open = h_left - gap_open
            e_extend = e_left - gap_extend
            if e_open >= e_extend:
                e_left = e_open
            else:
                e_left = e_extend
                code |= _E_EXTEND_BIT

            diag_score = h_diag + score_row[series_id]

            best = 0.0
            ptr = _STOP
            if diag_score > best:
                best, ptr = diag_score, _DIAG
            if e_left > best:
                best, ptr = e_left, _FROM_E
            if f_val > best:
                best, ptr = f_val, _FROM_F
            h_cur[j] = best
            ptr_row[j] = code | ptr
            h_left = best
            h_diag = h_up

            if best > best_score:
                best_score = best
                best_i, best_j = i, j

        ptr_rows.append(ptr_row)
        h_prev, h_cur = h_cur, h_prev
        f_prev, f_cur = f_cur, f_prev

    if best_score <= 0.0:
        return None

    pairs, query_span, series_span = _traceback(ptr_rows, start_i=best_i, start_j=best_j, glocal=False)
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

    table, query_ids, series_ids, _masked_id = _score_table(
        query, series, distance_fn=distance_fn, match_bonus=match_bonus, mismatch_penalty=mismatch_penalty
    )

    # Same memory layout as _local_align_ids: two rows of h/f, scalar e,
    # one packed pointer bytearray per row.
    h_prev = [0.0] * (m + 1)  # row 0 is free: zero cost at every series position
    h_cur = [0.0] * (m + 1)
    f_prev = [NEG_INF] * (m + 1)
    f_cur = [NEG_INF] * (m + 1)
    ptr_rows: list[bytearray] = [bytearray(m + 1)]

    for i, query_id in enumerate(query_ids, 1):
        score_row = table[query_id]
        ptr_row = bytearray(m + 1)
        # Column 0 for i>0 is real, gap-priced cost: explaining i query
        # items with zero series items consumed so far.
        h_col0 = -gap_open - gap_extend * (i - 1)
        h_cur[0] = h_col0
        ptr_row[0] = _FROM_F | (0 if i == 1 else _F_EXTEND_BIT)
        h_left = h_col0
        h_diag = h_prev[0]
        e_left = NEG_INF

        for j, series_id in enumerate(series_ids, 1):
            h_up = h_prev[j]
            f_open = h_up - gap_open
            f_extend = f_prev[j] - gap_extend
            if f_open >= f_extend:
                f_val = f_open
                code = 0
            else:
                f_val = f_extend
                code = _F_EXTEND_BIT
            f_cur[j] = f_val

            e_open = h_left - gap_open
            e_extend = e_left - gap_extend
            if e_open >= e_extend:
                e_left = e_open
            else:
                e_left = e_extend
                code |= _E_EXTEND_BIT

            diag_score = h_diag + score_row[series_id]

            # No zero alternative here -- unlike local_align, the path can
            # never "restart"; every cell must be reached via a real match
            # or gap continuation from what came before.
            if diag_score >= e_left and diag_score >= f_val:
                best, ptr = diag_score, _DIAG
            elif e_left >= f_val:
                best, ptr = e_left, _FROM_E
            else:
                best, ptr = f_val, _FROM_F
            h_cur[j] = best
            ptr_row[j] = code | ptr
            h_left = best
            h_diag = h_up

        ptr_rows.append(ptr_row)
        h_prev, h_cur = h_cur, h_prev
        f_prev, f_cur = f_cur, f_prev

    # Free end: the query must be fully consumed (row n, now in h_prev), but
    # the series may end anywhere -- pick whichever series position best
    # explains the whole query.
    best_score = NEG_INF
    best_j = 0
    for j in range(0, m + 1):
        if h_prev[j] > best_score:
            best_score = h_prev[j]
            best_j = j

    if best_score <= 0.0:
        return None

    pairs, query_span, series_span = _traceback(ptr_rows, start_i=n, start_j=best_j, glocal=True)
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
    if k <= 0 or not query or not series:
        return matches
    # One score table serves every round; only the mask changes between them.
    table, query_ids, series_ids, masked_id = _score_table(
        query, series, distance_fn=distance_fn, match_bonus=match_bonus, mismatch_penalty=mismatch_penalty
    )
    for _ in range(k):
        match = _local_align_ids(
            query_ids,
            _apply_mask(series_ids, mask, masked_id),
            table,
            gap_open=gap_open,
            gap_extend=gap_extend,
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
    ptr_rows: Sequence[bytearray],
    *,
    start_i: int,
    start_j: int,
    glocal: bool,
) -> tuple[list[tuple[int, int]], tuple[int, int], tuple[int, int]]:
    """Follow the packed pointers back from ``(start_i, start_j)``.

    ``local_align`` stops at the first H cell whose pointer is ``_STOP``:
    that is exactly the set of cells with ``h <= 0``, since a cell only gets
    a non-stop pointer when one of its candidates beats 0. ``glocal_align``
    has no zero floor and stops at the free-start boundary (``i == 0``).
    """
    pairs: list[tuple[int, int]] = []
    i, j = start_i, start_j
    end_i, end_j = i, j
    state = "H"
    while True:
        if state == "H":
            if glocal:
                if i == 0:
                    break
                ptr = ptr_rows[i][j] & _H_PTR_MASK
            else:
                ptr = ptr_rows[i][j] & _H_PTR_MASK
                if ptr == _STOP:
                    break
            if ptr == _DIAG:
                pairs.append((i - 1, j - 1))
                i, j = i - 1, j - 1
            elif ptr == _FROM_E:
                state = "E"
            else:
                state = "F"
        elif state == "E":
            opened = not (ptr_rows[i][j] & _E_EXTEND_BIT)
            j -= 1
            if opened:
                state = "H"
        else:  # state == "F"
            opened = not (ptr_rows[i][j] & _F_EXTEND_BIT)
            i -= 1
            if opened:
                state = "H"

    pairs.reverse()
    query_span = (i, end_i - 1)
    series_span = (j, end_j - 1)
    return pairs, query_span, series_span
