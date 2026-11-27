"""Two-sided momentum rating: how strongly a stock is moving, up OR down.

Five current-state checks. Each scores +1 (up), -1 (down) or 0:
  1. price vs 200-day average            above +1 / below -1
  2. price vs 50-day average             above +1 / below -1
  3. 50-day vs 200-day average           above +1 / below -1
  4. 6-month return vs SPY's             beats +1 / lags -1
  5. distance from 52-week high          within 15% +1 / more than 25% below -1 / else 0
Score -5..+5:
  +3..+5 Strong up | +1..+2 Up | 0 Neutral | -1..-2 Down | -3..-5 Strong down
Stocks with under 200 days of history: "New".
A check whose data is missing scores 0 and is named in the reason
("missing: 6m return"), so a gap never silently pulls a rating down.
Thresholds come from settings.yaml -> momentum.
(History: an earlier up-only version rated crashing stocks "Low" or even
"Medium"; this version reports strong downtrends as strongly as uptrends.)
"""
from __future__ import annotations
import pandas as pd

NAMES = ["vs 200d avg", "vs 50d avg", "50d vs 200d", "6m vs SPY", "vs 52w high"]


def _vote(up, available: bool) -> int:
    if not available:
        return 0
    return 1 if up else -1


def rate(row: pd.Series, spy_6m: float, near_high: float = 0.85,
         far_below_high: float = 0.75, strong_score: int = 3) -> tuple[str, int, str]:
    if pd.isna(row.get("SMA200")):
        return "New", 0, "under 200 days of history"
    have = lambda *k: all(pd.notna(row.get(x)) for x in k)
    missing = []
    def vote(name, keys, up_fn):
        if not have(*keys):
            missing.append(name); return 0
        return 1 if up_fn() else -1
    pts = [
        vote("price/200d", ("close", "SMA200"), lambda: row["close"] > row["SMA200"]),
        vote("50d avg", ("close", "SMA50"), lambda: row["close"] > row["SMA50"]),
        vote("50d/200d", ("SMA50", "SMA200"), lambda: row["SMA50"] > row["SMA200"]),
        0 if pd.isna(spy_6m) else vote("6m return", ("p6m",), lambda: row["p6m"] > spy_6m),
    ]
    if pd.isna(spy_6m):
        missing.append("SPY 6m return")
    if have("close", "hi52"):
        off = row["close"] / row["hi52"]
        pts.append(1 if off >= near_high else (-1 if off < far_below_high else 0))
    else:
        off = None; missing.append("52w high"); pts.append(0)
    score = sum(pts)
    label = ("Strong up" if score >= strong_score else "Up" if score >= 1 else "Neutral" if score == 0
             else "Down" if score > -strong_score else "Strong down")
    parts = [f"score {score:+d}"]
    if have("p6m"): parts.append(f"6m {row['p6m']:+.0f}% (SPY {spy_6m:+.0f}%)")
    if have("p1m"): parts.append(f"1m {row['p1m']:+.0f}%")
    if off is not None: parts.append(f"{off - 1:+.0%} from 52w high")
    if missing: parts.append("missing: " + ", ".join(missing))
    return label, score, "; ".join(parts)


def rate_all(df: pd.DataFrame, spy_6m: float, cfg: dict | None = None) -> pd.DataFrame:
    """cfg = settings["momentum"]; defaults match settings.yaml."""
    cfg = cfg or {}
    kw = {k: cfg[k] for k in ("near_high", "far_below_high", "strong_score") if k in cfg}
    out = df.copy()
    out[["momentum", "score", "why"]] = out.apply(lambda r: pd.Series(rate(r, spy_6m, **kw)), axis=1)
    return out.sort_values(["score", "p6m"], ascending=[False, False])

if __name__ == "__main__":
    import sys
    import yaml
    cfg = yaml.safe_load(open("config/settings.yaml"))["momentum"]
    res = rate_all(pd.read_csv(sys.argv[1]), spy_6m=float(sys.argv[2]), cfg=cfg)
    print(res["momentum"].value_counts().to_string()); print()
    print(res[["symbol", "momentum", "why"]].to_string(index=False))



def early_signal(close: float, high_3m: float, low_3m: float,
                 down_pcts=(10, 20), up_pcts=(10, 20)) -> str:
    # pass settings["momentum"]["early_down_pcts"/"early_up_pcts"] from the caller
    """Fast move tag in BOTH directions, shown next to the slower rating.

    Tested 2016-2026 on 9 stocks (alerts per stock per year / false alarms):
      down 10% from 3-mo high: 2.1/yr, 66% then made a new high within 6 months
      down 20% from 3-mo high: 0.9/yr, 48%
      up 10% from 3-mo low:    2.1/yr, 56% then fell below the low within 6 months
      up 20% from 3-mo low:    1.2/yr, 32%
    Early tags are prompts to look, not buy/sell signals; the momentum
    rating confirms (later) whether the move turned into a trend.
    """
    off_hi = close / high_3m - 1
    off_lo = close / low_3m - 1
    if off_hi <= -down_pcts[1] / 100:
        return f"DOWN warning: {off_hi:+.0%} from 3-month high"
    if off_hi <= -down_pcts[0] / 100:
        return f"Down watch: {off_hi:+.0%} from 3-month high"
    if off_lo >= up_pcts[1] / 100:
        return f"UP strong: {off_lo:+.0%} from 3-month low"
    if off_lo >= up_pcts[0] / 100:
        return f"Up watch: {off_lo:+.0%} from 3-month low"
    return ""
