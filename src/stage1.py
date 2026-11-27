"""Stage 1: rank TradingView screener rows to a shortlist.

TradingView computes the screener server-side over all US stocks, so this
stage needs one MCP call instead of one per stock. Only the shortlist gets
daily price history in stage 2 (smoothness + sector-relative strength).

Input : screener JSON saved by the agent (rows with the columns listed in
        settings.stage1.columns) and SPY's Perf.6M.
Output: DataFrame of passing stocks with component scores and rank.
"""
from __future__ import annotations
import json
import pandas as pd

MAX_SANE_RETURN_PCT = 1000   # >10x in a year is usually a reverse split / bad data


def load_rows(path: str) -> pd.DataFrame:
    return pd.DataFrame(json.load(open(path))["data"]["rows"])


def pct_rank(s: pd.Series) -> pd.Series:
    return s.rank(pct=True)


def run(df: pd.DataFrame, settings: dict, spy_perf_6m: float) -> pd.DataFrame:
    disc = settings["universe"]["discovery"]
    st = settings["stage1"]
    out = df.copy()
    out["dollar_vol"] = out["AvgValue.Traded_10d"]

    # --- eligibility (each rule logged so a missing stock can be explained) ---
    rules = {
        "price_ok": out["close"] >= disc["min_price"],
        "liquid": out["dollar_vol"] >= disc["min_avg_dollar_volume"],
        "above_sma200": out["close"] > out["SMA200"],
        "sma50_above_sma200": out["SMA50"] > out["SMA200"],
        "sane_data": out["Perf.Y"].abs() < MAX_SANE_RETURN_PCT,
        "not_pinned": ~((out["Volatility.M"] < st["pinned_max_volatility_m"])
                        & (out["close"] / out["price_52_week_high"] >= st["pinned_near_high"])),
    }
    for k, v in rules.items():
        out[k] = v.fillna(False)
    out["eligible"] = pd.concat([out[k] for k in rules], axis=1).all(axis=1)
    e = out[out["eligible"]].copy()

    # --- components (higher = better) ---
    # 12-1 momentum: 12-month return excluding the latest month
    e["mom_12_1"] = (1 + e["Perf.Y"] / 100) / (1 + e["Perf.1M"] / 100) - 1
    # divide by volatility so low-beta steady names compete fairly
    e["vol_adj_mom"] = e["mom_12_1"] / e["Volatility.M"].clip(lower=st["volatility_floor_m"])
    e["near_52w_high"] = e["close"] / e["price_52_week_high"]
    # return beyond what beta x market explains (6 months)
    e["residual_6m"] = e["Perf.6M"] - e["beta_1_year"].fillna(1.0) * spy_perf_6m

    comps = ["vol_adj_mom", "near_52w_high", "residual_6m"]
    for c in comps:
        e[f"{c}_rank"] = pct_rank(e[c])
    e["stage1_score"] = e[[f"{c}_rank" for c in comps]].mean(axis=1)
    e = e.sort_values("stage1_score", ascending=False).reset_index(drop=True)
    e.attrs["pinned"] = out.loc[~out["not_pinned"] & out["liquid"], "symbol"].tolist()
    return e


if __name__ == "__main__":
    import sys, yaml
    s = yaml.safe_load(open("config/settings.yaml"))
    df = load_rows(sys.argv[1])
    res = run(df, s, spy_perf_6m=float(sys.argv[2]))
    n = s["stage1"]["shortlist_size"]

    print(f"{len(df)} rows in, {len(res)} eligible")
    print("excluded as pinned (likely pending acquisition):", ", ".join(res.attrs["pinned"]))
    print(f"top {n}:")
    cols = ["symbol", "close", "Perf.6M", "Perf.Y", "beta_1_year", "Volatility.M",
            "near_52w_high", "stage1_score"]
    print(res[cols].head(n).round(2).to_string(index=False))
