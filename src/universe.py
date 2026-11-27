"""Build the scan universe from TradingView screener snapshots.

Inputs (saved by the agent from the TradingView MCP connector):
  data/cache/raw/sp500_screen.json, ndx_symbols.txt,
  discovery_lowprice.json, discovery_highprice.json
Output: data/cache/universe.csv  (symbol, sources, close, avg_dollar_vol_30d)

Watchlists are deliberately NOT part of the backtest universe: they were
picked with hindsight and would flatter results. They are added at live-scoring time.
"""
from __future__ import annotations
import json
from pathlib import Path
import pandas as pd

RAW = Path("data/cache/raw")


def _rows(path: Path) -> list[dict]:
    return json.loads(path.read_text())["data"]["rows"]


def build(settings: dict) -> pd.DataFrame:
    disc = settings["universe"]["discovery"]
    recs: dict[str, dict] = {}

    def add(sym, src, row=None):
        r = recs.setdefault(sym, {"symbol": sym, "sources": set()})
        r["sources"].add(src)
        if row:
            r["close"] = row.get("close")
            r["avg_dollar_vol_30d"] = (row.get("close") or 0) * (row.get("average_volume_30d_calc") or 0)

    for row in _rows(RAW / "sp500_screen.json"):
        add(row["symbol"], "sp500", row)
    for t in (RAW / "ndx_symbols.txt").read_text().split():
        add(f"NASDAQ:{t}", "ndx")

    for f in ("discovery_lowprice.json", "discovery_highprice.json"):
        for row in _rows(RAW / f):
            close = row.get("close") or 0
            dv = close * (row.get("average_volume_30d_calc") or 0)
            if close >= disc["min_price"] and dv >= disc["min_avg_dollar_volume"]:
                add(row["symbol"], "discovery", row)

    df = pd.DataFrame(recs.values())
    df["sources"] = df["sources"].map(lambda s: "+".join(sorted(s)))
    # Guard: every source must use EXCHANGE:TICKER, or a stock would appear twice
    bare = df.loc[~df["symbol"].str.contains(":"), "symbol"].tolist()
    tick = df["symbol"].str.split(":").str[-1]
    dups = sorted(df.loc[tick.duplicated(keep=False), "symbol"])
    if bare or dups:
        raise ValueError(f"universe symbols inconsistent: bare={bare[:10]} dups={dups[:10]}")
    return df.sort_values("symbol").reset_index(drop=True)


if __name__ == "__main__":
    import yaml
    s = yaml.safe_load(open("config/settings.yaml"))
    df = build(s)
    df.to_csv("data/cache/universe.csv", index=False)
    print(len(df), "symbols")
    print(df["sources"].value_counts().to_string())
