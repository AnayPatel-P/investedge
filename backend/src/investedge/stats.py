"""Statistical checks on the backtest: false discoveries, range coverage, interval scores.

Kupiec and Christoffersen follow the implementations in my Breach project (VaR backtesting).
"""

import math
from collections.abc import Sequence

import numpy as np
import pandas as pd
from scipy.stats import binom, chi2

BANDS = {80: 0.2, 95: 0.05}  # band -> expected miss rate


def bh_adjust(p: pd.Series) -> pd.Series:
    """Benjamini-Hochberg q-values (false discovery rate), NaNs left out and kept as NaN."""
    valid = p.dropna()
    m = len(valid)
    order = valid.sort_values()
    raw = order.to_numpy() * m / np.arange(1, m + 1)
    q = np.minimum.accumulate(raw[::-1])[::-1].clip(max=1.0)
    return pd.Series(q, index=order.index).reindex(p.index)


def _xlogy(x: float, y: float) -> float:
    return 0.0 if x == 0 else x * math.log(y)


def kupiec_pof(misses: int, n: int, p: float) -> tuple[float, float]:
    """Likelihood-ratio test that the miss rate equals p. Returns (LR, p-value), chi2 1 df."""
    rate = misses / n
    null = _xlogy(n - misses, 1 - p) + _xlogy(misses, p)
    alt = _xlogy(n - misses, 1 - rate) + _xlogy(misses, rate)
    lr = max(0.0, -2 * (null - alt))
    return lr, float(chi2.sf(lr, 1))


def kupiec_size(n: int, p: float, alpha: float = 0.05) -> float:
    """Exact chance a correctly calibrated band is rejected at `alpha` with n observations.
    With small n the chi2 approximation is far from alpha, so this is the honest baseline."""
    return float(sum(binom.pmf(x, n, p) for x in range(n + 1) if kupiec_pof(x, n, p)[1] < alpha))


def christoffersen_ind(misses: Sequence[bool]) -> float:
    """Markov independence test p-value (chi2, 1 df): does a miss make the next miss more
    or less likely? 1.0 when there are no misses or no hits."""
    seq = [bool(b) for b in misses]
    n = {(a, b): 0 for a in (False, True) for b in (False, True)}
    for prev, cur in zip(seq, seq[1:], strict=False):
        n[(prev, cur)] += 1
    n00, n01, n10, n11 = n[(False, False)], n[(False, True)], n[(True, False)], n[(True, True)]

    def ratio(a: int, b: int) -> float:
        return a / b if b else 0.0

    p01, p11 = ratio(n01, n00 + n01), ratio(n11, n10 + n11)
    pi = ratio(n01 + n11, n00 + n01 + n10 + n11)
    null = _xlogy(n00 + n10, 1 - pi) + _xlogy(n01 + n11, pi)
    alt = _xlogy(n00, 1 - p01) + _xlogy(n01, p01) + _xlogy(n10, 1 - p11) + _xlogy(n11, p11)
    lr = max(0.0, -2 * (null - alt))
    return float(chi2.sf(lr, 1))


def band_tests(backtest: pd.DataFrame, model: str, band: int, step: int) -> pd.DataFrame:
    """Per symbol: Kupiec and Christoffersen on the `band`% range at one horizon.

    Steps within a replay share one forecast path, so their misses aren't independent;
    one observation per replay (12 per stock) keeps the tests valid."""
    rows = backtest[(backtest["model"] == model) & (backtest["step"] == step)].dropna(
        subset=["actual", f"lo_{band}", f"hi_{band}"]
    )
    rows = rows.assign(
        miss=(rows["actual"] < rows[f"lo_{band}"]) | (rows["actual"] > rows[f"hi_{band}"])
    )
    out = {}
    for symbol, g in rows.sort_values("origin").groupby("symbol"):
        seq = g["miss"].tolist()
        out[symbol] = {
            "n": len(seq),
            "misses": sum(seq),
            "kupiec_p": kupiec_pof(sum(seq), len(seq), BANDS[band])[1],
            "ind_p": christoffersen_ind(seq),
        }
    return pd.DataFrame.from_dict(out, orient="index")


def wis(rows: pd.DataFrame) -> pd.Series:
    """Weighted interval score (Bracher et al. 2021), an approximation of CRPS from the median
    and the 80% and 95% bands. Lower is better; it punishes both wide bands and misses."""
    y = rows["actual"]
    total = 0.5 * (y - rows["mean"]).abs()
    for band, a in BANDS.items():
        lo, hi = rows[f"lo_{band}"], rows[f"hi_{band}"]
        score = (hi - lo) + 2 / a * (lo - y).clip(lower=0) + 2 / a * (y - hi).clip(lower=0)
        total = total + a / 2 * score
    return total / (len(BANDS) + 0.5)
