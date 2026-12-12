import random
import sys

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / "research"))
import run_permutation as p  # noqa: E402


def bars(n=30):
    out, c = [], 100.0
    for i in range(n):
        o = c * (1 + 0.003 * ((i % 5) - 2))
        h, low, c = o * 1.01, o * 0.985, o * (1 + 0.004 * ((i % 3) - 1))
        out.append({"d": f"2020-01-{i + 1:02d}", "o": o, "h": h, "l": low, "c": c, "v": 1000 + i})
    return out


def test_shuffle_keeps_first_bar_dates_volumes_and_length():
    b = bars()
    s = p.shuffle(b, random.Random(1))
    assert len(s) == len(b) and s[0] == b[0]
    assert [x["d"] for x in s] == [x["d"] for x in b] and [x["v"] for x in s] == [x["v"] for x in b]


def test_shuffled_bars_are_valid_and_keep_the_multiset_of_day_shapes():
    b = bars()
    s = p.shuffle(b, random.Random(1))
    assert all(x["h"] >= max(x["o"], x["c"]) - 1e-9 and x["l"] <= min(x["o"], x["c"]) + 1e-9 for x in s)
    shape = lambda xs: sorted(round(x["c"] / x["o"], 9) for x in xs[1:])  # noqa: E731
    assert shape(s) == pytest.approx(shape(b), abs=1e-9)
    assert s != b


def test_shuffle_is_deterministic_for_a_seed_and_differs_between_seeds():
    b = bars()
    assert p.shuffle(b, random.Random(5)) == p.shuffle(b, random.Random(5))
    assert p.shuffle(b, random.Random(5)) != p.shuffle(b, random.Random(6))


def test_p_value_counts_permuted_results_at_least_as_good_with_plus_one():
    assert p.p_value(0.3, [0.1, 0.2, 0.3, 0.4]) == pytest.approx(3 / 5)
    assert p.p_value(1.0, [0.1] * 199) == pytest.approx(1 / 200)
