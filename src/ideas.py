"""New ideas: strongest uptrends in the whole US market that are NOT on your
watchlists or in your portfolio, mid cap ($2B) and above.

Stage 1 (src/stage1.py) ranks the TradingView screener rows. TradingView's
connector does not return market cap, so Finnhub supplies it (and the
industry) for the top candidates only: data/run/idea_profiles.json
  {"TICKER": {"cap_b": float|None, "industry": str, "name": str}}
"""
from __future__ import annotations
import pandas as pd


def _from_high(off: float) -> str:
    return "at its 52-week high" if off > -0.005 else f"{off:.0%} from its 52-week high"


def rank_early(rows: pd.DataFrame, settings: dict) -> pd.DataFrame:
    """Rank recent movers: up >= early_min_1m_pct over a month, still up this week,
    above the 50-day average. Score = rank of (1-month return / volatility) +
    rank of 1-week return, so steady climbs beat single spikes."""
    d, st, rep = settings["universe"]["discovery"], settings["stage1"], settings["report"]
    df = rows.copy()
    vol = df["Volatility.M"].clip(lower=st["volatility_floor_m"])
    ok = ((df["close"] >= d["min_price"]) & (df["AvgValue.Traded_10d"] >= d["min_avg_dollar_volume"])
          & (df["Perf.1M"] >= rep["early_min_1m_pct"]) & (df["Perf.W"] > 0) & (df["close"] > df["SMA50"])
          & (df["Perf.1M"].abs() < 300)                                   # bad data / reverse splits
          & ~((df["Volatility.M"] < st["pinned_max_volatility_m"])        # pinned by a takeover
              & (df["close"] / df["price_52_week_high"] >= st["pinned_near_high"])))
    e = df[ok.fillna(False)].copy()
    e["early_score"] = (e["Perf.1M"] / vol[ok.fillna(False)]).rank(pct=True) + e["Perf.W"].rank(pct=True)
    return e.sort_values("early_score", ascending=False).reset_index(drop=True)


def pick_early(ranked: pd.DataFrame, exclude: set[str], profiles: dict, min_cap_b: float, top: int) -> list[dict]:
    out = []
    for _, r in ranked.iterrows():
        sym = r["symbol"]; t = sym.split(":")[-1]
        p = profiles.get(t)
        if sym in exclude or not p or p.get("cap_b") is None or p["cap_b"] < min_cap_b:
            continue
        out.append({"symbol": t, "name": p.get("name", ""), "industry": p.get("industry", ""), "cap_b": p["cap_b"],
                    "p1m": r["Perf.1M"], "p1w": r["Perf.W"],
                    "why": f"+{r['Perf.1M']:.0f}% in a month, {r['Perf.W']:+.0f}% this week"})
        if len(out) >= top:
            break
    return out


def candidates(ranked: pd.DataFrame, exclude: set[str], n: int = 40) -> list[str]:
    """Tickers to look up on Finnhub (top n by stage-1 score, not already followed)."""
    return [s.split(":")[-1] for s in ranked.loc[~ranked["symbol"].isin(exclude), "symbol"].head(n)]


def pick(ranked: pd.DataFrame, exclude: set[str], profiles: dict, min_cap_b: float, top: int) -> list[dict]:
    out = []
    for _, r in ranked.iterrows():
        sym = r["symbol"]; t = sym.split(":")[-1]
        if sym in exclude or t not in profiles:
            continue
        p = profiles[t]
        if p.get("cap_b") is None or p["cap_b"] < min_cap_b:   # unknown size is left out, not guessed
            continue
        out.append({"symbol": t, "name": p.get("name", ""), "industry": p.get("industry", ""),
                    "cap_b": p["cap_b"], "p6m": r["Perf.6M"], "py": r["Perf.Y"],
                    "off_high": r["close"] / r["price_52_week_high"] - 1, "beta": r.get("beta_1_year"),
                    "why": f"+{r['Perf.6M']:.0f}% in 6 months, {_from_high(r['close'] / r['price_52_week_high'] - 1)}, "
                           f"beta {r['beta_1_year']:.1f}"})
        if len(out) >= top:
            break
    return out


def main() -> None:
    """Rank the saved screener file, then get size + industry from Finnhub (plain HTTP).
    Writes data/run/ideas.json. Needs FINNHUB_API_KEY; SPY 6m return from quotes."""
    import glob, json, os, sys, time, urllib.request
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent))
    import config, stage1
    s = config.load()
    run = Path("data/run")
    files = sorted(glob.glob(str(run / "screen_*.json")))
    if not files:
        json.dump([], open(run / "ideas.json", "w")); print("no screener files; ideas skipped"); return
    rows = pd.concat([stage1.load_rows(f) for f in files]).drop_duplicates("symbol")
    inp = json.load(open(run / "run_input.json"))
    ranked = stage1.run(rows, s, spy_perf_6m=inp["spy"]["p6m"])
    exclude = {x for v in inp["watchlists"].values() for x in v} | set(inp["symbol_map"].values())
    d = s["universe"]["discovery"]
    key = os.environ["FINNHUB_API_KEY"]
    prof = {}
    for t in candidates(ranked, exclude, d["finnhub_candidates"]):
        with urllib.request.urlopen(f"https://finnhub.io/api/v1/stock/profile2?symbol={t}&token={key}", timeout=20) as r:
            p = json.load(r)
        cap = p.get("marketCapitalization")
        prof[t] = {"cap_b": cap / 1000 if cap is not None else None,
                   "industry": p.get("finnhubIndustry") or "", "name": p.get("name") or ""}
        time.sleep(1.1)
    picked = pick(ranked, exclude, prof, d["min_market_cap_usd_b"], s["report"]["max_long_ideas"] + 5)
    json.dump(picked, open(run / "ideas.json", "w"), indent=1, default=float)

    early = []
    efiles = sorted(glob.glob(str(run / "early_*.json")))
    if efiles:
        erows = pd.concat([stage1.load_rows(f) for f in efiles]).drop_duplicates("symbol")
        er = rank_early(erows, s)
        ex2 = exclude | {r["symbol"] for _, r in ranked.iterrows() if r["symbol"].split(":")[-1] in {i["symbol"] for i in picked}}
        for t in [x.split(":")[-1] for x in er.loc[~er["symbol"].isin(ex2), "symbol"].head(s["report"]["early_finnhub_candidates"])]:
            if t in prof:
                continue
            with urllib.request.urlopen(f"https://finnhub.io/api/v1/stock/profile2?symbol={t}&token={key}", timeout=20) as r:
                p = json.load(r)
            cap = p.get("marketCapitalization")
            prof[t] = {"cap_b": cap / 1000 if cap is not None else None,
                       "industry": p.get("finnhubIndustry") or "", "name": p.get("name") or ""}
            time.sleep(1.1)
        early = pick_early(er, ex2, prof, d["min_market_cap_usd_b"], s["report"]["max_early_ideas"] + 5)
    json.dump(early, open(run / "early_ideas.json", "w"), indent=1, default=float)
    print(f"{len(picked)} steady + {len(early)} early idea candidates -> data/run/ (agent checks news next)")


if __name__ == "__main__":
    main()
