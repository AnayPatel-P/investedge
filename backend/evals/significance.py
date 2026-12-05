"""Are the models' wins real, and are their ranges honest?

Reads the backtest replays from a static export (the same JSON the demo site serves) and prints:
  1. one-sided Diebold-Mariano per stock vs the naive guess, raw and Benjamini-Hochberg corrected
  2. Kupiec (miss rate) and Christoffersen (misses bunching up) on the 80% and 95% ranges,
     one observation per replay at day 1 and day 30; Kupiec is compared with its exact
     false-rejection rate at 12 replays, and the miss rate per replay date shows how much
     the shares depend on a few shared bad months
  3. weighted interval score (a CRPS approximation) vs the naive guess

    uv run python evals/significance.py [path/to/exported/data]
"""

import json
import sys
from pathlib import Path

import pandas as pd

from investedge import stats
from investedge.backtest import BASELINE, dm_pvalues

MODELS = ("arima", "ets", "prophet", "garch")

root = Path(sys.argv[1] if len(sys.argv) > 1 else "../frontend/public/data")
frames = []
for f in sorted(root.glob("stocks/*/backtest.json")):
    bt = json.loads(f.read_text() or "null")
    if not bt or not bt.get("runs"):
        continue
    for origin, models in bt["runs"].items():
        for model, steps in models.items():
            frames.append(
                pd.DataFrame(steps).assign(symbol=bt["symbol"], model=model, origin=origin)
            )
rows = pd.concat(frames)
print(f"{rows['symbol'].nunique()} stocks, {rows['origin'].nunique()} replay dates\n")

print("1. Beats the naive guess (one-sided Diebold-Mariano)")
for model in ("arima", "ets", "prophet"):
    p = dm_pvalues(rows, model).dropna()
    q = stats.bh_adjust(p)
    print(
        f"   {model:8} p<0.05 on {(p < 0.05).sum():3} of {len(p)}"
        f"   after BH (FDR 5%): {(q < 0.05).sum()}"
    )

print("\n2. Range coverage, share of stocks where the test rejects at 5%")
for band in (80, 95):
    size = stats.kupiec_size(12, stats.BANDS[band])
    print(f"   {band}% range (a calibrated range is rejected {size:.1%} of the time by chance)")
    for model in MODELS:
        parts = []
        for step in (1, 30):
            t = stats.band_tests(rows, model, band, step)
            rejected = t["kupiec_p"] < 0.05
            narrow = rejected & (t["misses"] / t["n"] > stats.BANDS[band])
            parts.append(
                f"day {step:2}: caught {1 - t['misses'].sum() / t['n'].sum():.0%},"
                f" rejected {rejected.mean():5.1%} (too narrow {narrow.mean():5.1%}),"
                f" bunching {(t['ind_p'] < 0.05).mean():4.1%}"
            )
        print(f"     {model:8} " + "   ".join(parts))
        at30 = rows[(rows["model"] == model) & (rows["step"] == 30)].dropna(subset=["actual"])
        miss = (at30["actual"] < at30[f"lo_{band}"]) | (at30["actual"] > at30[f"hi_{band}"])
        by_date = miss.groupby(at30["origin"]).mean()
        print(
            f"              day 30 miss rate by replay date: {by_date.min():.0%} to {by_date.max():.0%}"
        )

print("\n3. Weighted interval score vs the naive guess (lower is better)")
scored = rows.dropna(subset=["actual", "mean", "lo_80", "hi_80", "lo_95", "hi_95"])
w = scored.assign(wis=stats.wis(scored)).groupby(["symbol", "model"])["wis"].mean().unstack()
for model in MODELS:
    skill = 1 - w[model] / w[BASELINE]
    print(
        f"   {model:8} better than naive on {(skill > 0.01).mean():5.1%} of stocks,"
        f" median {skill.median():+.1%}"
    )
