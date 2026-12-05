"""How many stocks beat the naive guess by a statistically significant margin?

Reads the backtest replays from a static export (the same JSON the demo site serves) and
runs a one-sided Diebold-Mariano test per stock and model.

    uv run python evals/significance.py [path/to/exported/data]
"""

import json
import sys
from pathlib import Path

import pandas as pd

from investedge.backtest import dm_pvalues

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
n = rows["symbol"].nunique()
for model in ("arima", "ets", "prophet"):
    p = dm_pvalues(rows, model).dropna()
    print(
        f"{model:8} beats naive at p<0.05 on {(p < 0.05).sum()} of {len(p)} stocks tested ({n} in the backtest)"
    )
