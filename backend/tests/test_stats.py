import numpy as np
import pandas as pd
import pytest

from investedge import stats


def test_bh_adjust_matches_hand_computation() -> None:
    # sorted 0.01, 0.03, 0.04, 0.2 -> p*m/rank 0.04, 0.06, 0.0533, 0.2 -> running min from the top
    q = stats.bh_adjust(pd.Series([0.01, 0.04, 0.03, 0.2], index=list("abcd")))
    assert q.round(4).tolist() == [0.04, 0.0533, 0.0533, 0.2]
    assert q.index.tolist() == list("abcd")


def test_bh_adjust_ignores_nan() -> None:
    q = stats.bh_adjust(pd.Series([0.01, np.nan, 0.04]))
    assert np.isnan(q.iloc[1])
    assert q.iloc[0] == pytest.approx(0.02) and q.iloc[2] == pytest.approx(0.04)


def test_kupiec_matches_hand_computation() -> None:
    lr, p = stats.kupiec_pof(3, 12, 0.05)
    assert lr == pytest.approx(5.40163, abs=1e-4)
    assert p == pytest.approx(0.020118, abs=1e-5)
    assert stats.kupiec_pof(0, 12, 0.05)[1] == pytest.approx(0.267205, abs=1e-5)


def test_kupiec_exact_size_with_12_replays() -> None:
    # Under correct coverage, how often does a 5% test reject? Exact binomial sum, not 5%.
    assert stats.kupiec_size(12, 0.05) == pytest.approx(0.019568, abs=1e-5)
    assert stats.kupiec_size(12, 0.20) == pytest.approx(0.088125, abs=1e-5)


def test_christoffersen_flags_clustered_misses() -> None:
    clustered = [False] * 6 + [True] * 6
    alternating = [False, True] * 6
    assert stats.christoffersen_ind(clustered) < 0.01
    assert stats.christoffersen_ind(alternating) < 0.01  # too regular is also not independent
    assert stats.christoffersen_ind([False] * 12) == 1.0  # no misses: nothing to test


def test_wis_matches_hand_computation() -> None:
    # 80% band [95, 105], 95% band [90, 110], median 102
    row = {"mean": 102.0, "lo_80": 95.0, "hi_80": 105.0, "lo_95": 90.0, "hi_95": 110.0}
    # y=100 inside both: (0.5*2 + 0.1*10 + 0.025*20) / 2.5 = 1.0
    assert stats.wis(pd.DataFrame([{**row, "actual": 100.0}])).iloc[0] == pytest.approx(1.0)
    # y=112 outside both: (0.5*10 + 0.1*(10 + 10*7) + 0.025*(20 + 40*2)) / 2.5 = 6.2
    assert stats.wis(pd.DataFrame([{**row, "actual": 112.0}])).iloc[0] == pytest.approx(6.2)


def _band_frame(misses: list[bool]) -> pd.DataFrame:
    rows = []
    for o, miss in enumerate(misses):
        actual = 120.0 if miss else 100.0
        for step in (1, 2):
            rows.append(
                (
                    "X",
                    "arima",
                    f"2026-{o + 1:02d}-01",
                    step,
                    actual,
                    100.0,
                    95.0,
                    105.0,
                    90.0,
                    110.0,
                )
            )
    cols = [
        "symbol",
        "model",
        "origin",
        "step",
        "actual",
        "mean",
        "lo_80",
        "hi_80",
        "lo_95",
        "hi_95",
    ]
    return pd.DataFrame(rows, columns=cols)


def test_band_tests_one_observation_per_replay() -> None:
    out = stats.band_tests(_band_frame([True, True, True] + [False] * 9), "arima", band=95, step=1)
    r = out.loc["X"]
    assert r["n"] == 12 and r["misses"] == 3
    assert r["kupiec_p"] == pytest.approx(0.020118, abs=1e-5)
    assert r["ind_p"] < 0.05  # the three misses are back to back
