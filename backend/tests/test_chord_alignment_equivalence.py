"""The optimized chord_alignment DP must match the frozen reference exactly.

``tests/_frozen_chord_alignment.py`` is a verbatim copy of
``app/alignment/chord_alignment.py`` taken before the distance-table /
rolling-row rewrite. It must not be edited. These tests run both on seeded
random inputs and require identical scores (bit-for-bit), spans and pairs.
"""

from __future__ import annotations

import random

import pytest

from app.alignment import chord_alignment as new
from tests import _frozen_chord_alignment as frozen

# (gap_open, gap_extend, match_bonus, mismatch_penalty)
SETTINGS = [
    (1.0, 0.5, 1.0, 1.0),
    (2.0, 0.25, 1.0, 1.0),
    (0.5, 0.5, 1.0, 0.5),
    (1.5, 0.1, 2.0, 1.0),
    (0.3, 0.05, 1.0, 2.0),
]

CASES_PER_SETTING = 60  # 5 settings x 60 = 300 seeded cases per function


def _random_chord(rng: random.Random, pitch_range: int) -> frozenset[int]:
    size = rng.randint(1, 4)
    return frozenset(rng.randrange(60, 60 + pitch_range) for _ in range(size))


def _random_sequence(rng: random.Random, pitch_range: int) -> list[frozenset[int]]:
    return [_random_chord(rng, pitch_range) for _ in range(rng.randint(1, 60))]


def _case(seed: int):
    rng = random.Random(seed)
    # Small pitch ranges force repeated chords and score ties.
    pitch_range = rng.choice([3, 5, 8])
    query = _random_sequence(rng, pitch_range)
    if rng.random() < 0.5:
        # Embed a noisy copy of the query so long real matches occur.
        series = _random_sequence(rng, pitch_range)[: rng.randint(0, 20)]
        series += [item if rng.random() < 0.8 else _random_chord(rng, pitch_range) for item in query]
        series += _random_sequence(rng, pitch_range)[: rng.randint(0, 20)]
        series = series[:60] or [query[0]]
    else:
        series = _random_sequence(rng, pitch_range)
    mask = [rng.random() < 0.75 for _ in series]
    return query, series, mask


def _same(a, b) -> None:
    if a is None or b is None:
        assert a is None and b is None
        return
    assert a.score == b.score
    assert a.query_range == b.query_range
    assert a.series_range == b.series_range
    assert a.pairs == b.pairs


def _params(setting):
    gap_open, gap_extend, match_bonus, mismatch_penalty = setting
    return {
        "distance_fn": new.chord_distance,
        "gap_open": gap_open,
        "gap_extend": gap_extend,
        "match_bonus": match_bonus,
        "mismatch_penalty": mismatch_penalty,
    }


CASES = [(setting, seed) for setting in SETTINGS for seed in range(CASES_PER_SETTING)]


@pytest.mark.parametrize(("setting", "seed"), CASES)
def test_local_and_glocal_match_frozen(setting, seed):
    query, series, mask = _case(seed * 7919 + SETTINGS.index(setting))
    params = _params(setting)

    _same(new.local_align(query, series, **params), frozen.local_align(query, series, **params))
    _same(
        new.local_align(query, series, series_mask=mask, **params),
        frozen.local_align(query, series, series_mask=mask, **params),
    )
    _same(new.glocal_align(query, series, **params), frozen.glocal_align(query, series, **params))
    # Swapped roles too (series shorter than query, etc.).
    _same(new.glocal_align(series, query, **params), frozen.glocal_align(series, query, **params))


@pytest.mark.parametrize(("setting", "seed"), CASES)
def test_top_k_matches_frozen(setting, seed):
    query, series, _mask = _case(seed * 104729 + SETTINGS.index(setting))
    rng = random.Random(seed)
    params = _params(setting)
    kwargs = {
        "k": rng.choice([1, 3, 8]),
        "min_average_score": rng.choice([0.0, 0.3, 0.6]),
        "min_query_length": rng.choice([1, 3]),
    }
    got = new.top_k_matches(query, series, **params, **kwargs)
    want = frozen.top_k_matches(query, series, **params, **kwargs)
    assert len(got) == len(want)
    for a, b in zip(got, want, strict=True):
        _same(a, b)


def test_degenerate_inputs_match_frozen():
    params = _params(SETTINGS[0])
    chord = frozenset({60})
    for query, series in [([], [chord]), ([chord], []), ([], []), ([chord], [chord])]:
        _same(new.local_align(query, series, **params), frozen.local_align(query, series, **params))
        _same(new.glocal_align(query, series, **params), frozen.glocal_align(query, series, **params))
        got = new.top_k_matches(query, series, **params)
        want = frozen.top_k_matches(query, series, **params)
        assert len(got) == len(want)
        for a, b in zip(got, want, strict=True):
            _same(a, b)
    assert new.top_k_matches([chord], [chord], k=0, **params) == []
    # Fully masked series: nothing can match.
    _same(
        new.local_align([chord], [chord, chord], series_mask=[False, False], **params),
        frozen.local_align([chord], [chord, chord], series_mask=[False, False], **params),
    )


def test_cases_exercise_interesting_paths():
    """Guard against a vacuous suite: random cases must hit gaps, ties-heavy
    repeats, None results and multi-match top_k."""
    params = _params(SETTINGS[0])
    saw_gap = saw_none = saw_multi = False
    for seed in range(CASES_PER_SETTING):
        query, series, mask = _case(seed * 7919)
        match = frozen.local_align(query, series, series_mask=mask, **params)
        if match is None:
            saw_none = True
        else:
            q_len = match.query_range[1] - match.query_range[0] + 1
            s_len = match.series_range[1] - match.series_range[0] + 1
            if len(match.pairs) < max(q_len, s_len):
                saw_gap = True
        if len(frozen.top_k_matches(query, series, k=8, **params)) > 1:
            saw_multi = True
    assert saw_gap and saw_none and saw_multi
