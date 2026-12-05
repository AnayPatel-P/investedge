"""Rolling-origin backtest and model scorecard.

For each origin, a model is fit on prices *up to and including* the origin date only, then
its next `horizon` predictions are compared with what actually happened. Errors are averaged
over all steps and origins. The naive random walk ("tomorrow = today") is the baseline every
model must beat to have shown real skill.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

BASELINE = "naive"
Forecaster = Callable[[pd.Series, int], pd.DataFrame]


def origin_positions(
    n: int, horizon: int, origins: int, spacing: int, min_history: int
) -> list[int]:
    """Integer positions of origins, oldest first. The newest origin's window ends on the
    last observed day; earlier ones step back by `spacing`. Origins without enough history
    to fit are dropped."""
    last = n - 1 - horizon
    pos = [last - k * spacing for k in range(origins)]
    return sorted(p for p in pos if p + 1 >= min_history)


@dataclass
class SymbolBacktest:
    symbol: str
    rows: list[pd.DataFrame] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)


def backtest_symbol(
    symbol: str,
    close: pd.Series,
    models: dict[str, Forecaster],
    horizon: int,
    origins: int,
    spacing: int,
    min_history: int,
) -> SymbolBacktest:
    """Run every model at every origin. Never raises (errors are recorded per model)."""
    out = SymbolBacktest(symbol)
    for pos in origin_positions(len(close), horizon, origins, spacing, min_history):
        train = close.iloc[: pos + 1]  # <- the only data the model may see
        actual = close.iloc[pos + 1 : pos + 1 + horizon]
        for name, fn in models.items():
            if name in out.errors:
                continue
            try:
                fc = fn(train, horizon)
            except Exception as exc:  # noqa: BLE001
                out.errors[name] = repr(exc)[:300]
                continue
            out.rows.append(
                pd.DataFrame(
                    {
                        "symbol": symbol,
                        "model": name,
                        "origin": train.index[-1],
                        "step": np.arange(1, len(actual) + 1),
                        "date": actual.index,  # real trading dates, not projected ones
                        "actual": actual.to_numpy(),
                        "mean": fc["mean"].to_numpy()[: len(actual)],
                        "lo_80": fc["lo_80"].to_numpy()[: len(actual)],
                        "hi_80": fc["hi_80"].to_numpy()[: len(actual)],
                        "lo_95": fc["lo_95"].to_numpy()[: len(actual)],
                        "hi_95": fc["hi_95"].to_numpy()[: len(actual)],
                    }
                )
            )
    return out


def score(backtest: pd.DataFrame) -> pd.DataFrame:
    """Per (symbol, model): MAE, MAPE, band coverage, skill vs. the naive baseline."""
    df = backtest.assign(
        abs_err=(backtest["mean"] - backtest["actual"]).abs(),
        in_80=(backtest["actual"] >= backtest["lo_80"]) & (backtest["actual"] <= backtest["hi_80"]),
        in_95=(backtest["actual"] >= backtest["lo_95"]) & (backtest["actual"] <= backtest["hi_95"]),
    )
    df["ape"] = df["abs_err"] / df["actual"]
    out = (
        df.groupby(["symbol", "model"])
        .agg(
            n_origins=("origin", "nunique"),
            mae=("abs_err", "mean"),
            mape=("ape", "mean"),
            coverage_80=("in_80", "mean"),
            coverage_95=("in_95", "mean"),
        )
        .reset_index()
    )
    base = out[out["model"] == BASELINE].set_index("symbol")["mae"]
    out["skill"] = 1 - out["mae"] / out["symbol"].map(base)
    # "Beats baseline" needs a meaningful margin (1%), not a rounding-error win.
    out["beats_baseline"] = (out["skill"] > 0.01) & (out["model"] != BASELINE)
    return out


def dm_pvalues(backtest: pd.DataFrame, model: str) -> pd.Series:
    """One-sided Diebold-Mariano p-value per symbol that `model` has a lower absolute error
    than the naive baseline. Each origin's 30-day window is averaged into one loss
    difference; adjacent windows overlap, so the variance uses the DM rectangular kernel with
    one lag (never below the plain variance) plus the Harvey-Leybourne-Newbold small-sample
    correction (t with n-1 df).
    Origins a model failed on are dropped; fewer than 3 usable origins gives NaN."""
    from scipy import stats

    err = backtest.assign(e=(backtest["mean"] - backtest["actual"]).abs())
    wide = err[err["model"].isin([model, BASELINE])].pivot_table(
        index=["symbol", "origin", "step"], columns="model", values="e"
    )
    d = (wide[model] - wide[BASELINE]).groupby(["symbol", "origin"]).mean()

    def one(s: pd.Series) -> float:
        x = s.dropna().to_numpy(dtype=float)
        n = len(x)
        if n < 3:
            return float("nan")
        c = x - x.mean()
        # Overlap can only add positive autocorrelation; a negative lag-1 estimate is noise
        # and would shrink the variance toward zero, so it never goes below gamma0.
        var = float(c @ c + 2 * max(0.0, float(c[1:] @ c[:-1]))) / n
        if var <= 0:  # the same difference every time
            return 0.0 if x.mean() < 0 else 1.0
        k = np.sqrt((n - 3 + 2 / n) / n)  # HLN correction for h=2
        t = k * float(x.mean()) / np.sqrt(var / n)
        return float(stats.t.cdf(t, df=n - 1))

    return d.groupby(level="symbol").apply(one)


MODEL_NAMES = {
    "naive": "Naive baseline",
    "arima": "ARIMA",
    "ets": "ETS",
    "prophet": "Prophet",
    "garch": "GARCH",
}


def verdict(symbol: str, card: pd.DataFrame) -> str:
    """One plain-English line summarising a symbol's scorecard for beginners."""
    price_models = card[~card["model"].isin([BASELINE, "garch"])]
    winners = price_models[price_models["beats_baseline"]].sort_values("skill", ascending=False)
    if card.empty or price_models.empty:
        return f"Not enough history to test forecasts for {symbol} yet."
    if winners.empty:
        return (
            f"No model beat the simple guess 'the price stays where it is' for {symbol} over the "
            "past year. That's normal: short-term stock moves are mostly unpredictable."
        )
    best = winners.iloc[0]
    return (
        f"{MODEL_NAMES.get(best['model'], best['model'])} was {best['skill']:.0%} more accurate "
        f"than 'the price stays where it is' for {symbol} over the past year. Still, its typical "
        f"miss was {best['mape']:.1%} of the price, so treat forecasts as rough ranges."
    )


def coverage_note(card: pd.DataFrame) -> str | None:
    """Flag models whose 95% band caught the real price far less often than 95%."""
    bad = card[card["coverage_95"] < 0.8]
    if bad.empty:
        return None
    names = ", ".join(MODEL_NAMES.get(m, m) for m in bad["model"])
    return (
        f"Overconfident: the 95% range of {names} contained the real price less than 80% of the "
        "time. Their ranges are too narrow to trust as-is."
    )
