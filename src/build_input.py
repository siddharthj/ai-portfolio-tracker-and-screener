"""Assemble data/run/run_input.json from raw tool results saved by the agent.

The agent saves each tool result exactly as returned (no retyping numbers):
  data/run/quotes_*.json      get_symbol_data_batch results
  data/run/watchlists.json    list_watchlists result
  data/run/symbol_map.json    {"BROKER_TICKER": "EXCHANGE:TICKER"}
  data/run/ohlcv_<TICKER>.json  get_ohlcv (format=columns) since tracking start,
                                one per speculative holding
  data/run/news_flags.json    {"TICKER": [{"category", "title", "link"}]} (may be {})
  data/run/bars_<EXCHANGE>_<TICKER>.json  get_ohlcv (format=columns, count=12) for
                                symbols to check for streaks (see RUNBOOK step 7b)
  data/run/earnings.json      written by src/fetch_earnings.py (optional)
  data/run/events.json        [{"symbol", "date", "title"}] scheduled dates found in news (optional)
  data/run/weekly_<TICKER>.json  get_ohlcv (interval=1W, count=53, format=columns) per holding
Options and the positions file date come from data/holdings/ via holdings.py.
"""
from __future__ import annotations
import datetime as dt, glob, json, os, re
from pathlib import Path
import yaml

COLS = {"close": "close", "change": "change", "Perf.W": "p1w", "SMA50": "SMA50", "SMA200": "SMA200",
        "Perf.1M": "p1m", "Perf.6M": "p6m", "price_52_week_high": "hi52",
        "High.3M": "high_3m", "Low.3M": "low_3m", "High.All": "ath", "type": "type"}
RUN = Path("data/run")


def _load(p):
    raw = json.load(open(p))
    if isinstance(raw, list) and raw and "text" in raw[0]:   # some clients wrap results
        raw = json.loads(raw[0]["text"])
    return raw


def streak(closes: list[float]) -> tuple[int, int]:
    """(streak today, streak as of yesterday). +n = n higher closes in a row, -n = lower."""
    def run(c):
        n = 0
        for i in range(len(c) - 1, 0, -1):
            step = 1 if c[i] > c[i - 1] else -1 if c[i] < c[i - 1] else 0
            if step == 0 or (n and (step > 0) != (n > 0)):
                break
            n += step
        return n
    return run(closes), run(closes[:-1])


def main() -> None:
    import sys; sys.path.insert(0, str(Path(__file__).parent))
    import config, holdings
    s = config.load()
    quotes = {}
    for f in sorted(glob.glob(str(RUN / "quotes_*.json"))):
        for sym, d in _load(f)["data"].items():
            rec = quotes.setdefault(sym, {k2: None for k2 in COLS.values()})
            rec.update({k2: d[k] for k, k2 in COLS.items() if d.get(k) is not None})  # later batches fill gaps
    if "AMEX:SPY" not in quotes:
        raise SystemExit("AMEX:SPY missing from quotes")

    wl_cfg = s["universe"]["watchlists"]
    wl = {}
    for w in _load(RUN / "watchlists.json")["watchlists"]:
        if w.get("type") != "custom":                       # skip colour-flag lists
            continue
        if wl_cfg != "all_custom" and w["name"] not in wl_cfg:
            continue
        wl[w["name"]] = [x for x in w["symbols"] if not x.startswith("###")]  # drop section headers

    highs = {}
    for f in glob.glob(str(RUN / "ohlcv_*.json")):
        t = re.sub(r"^ohlcv_|\.json$", "", Path(f).name)
        bars = _load(f)["bars"]
        if bars.get("c"):
            highs[t] = max(bars["c"])

    # a holding's ohlcv file (trailing-stop history) also gives its streak: one call, two uses
    smap = json.load(open(RUN / "symbol_map.json"))
    for f in glob.glob(str(RUN / "ohlcv_*.json")):
        t = re.sub(r"^ohlcv_|\.json$", "", Path(f).name)
        c = (_load(f).get("bars") or {}).get("c") or []
        if smap.get(t) in quotes and len(c) >= 3:
            quotes[smap[t]]["streak"], quotes[smap[t]]["streak_prev"] = streak(c)
    for f in glob.glob(str(RUN / "bars_*.json")):
        sym = re.sub(r"^bars_|\.json$", "", Path(f).name).replace("_", ":", 1)
        c = (_load(f).get("bars") or {}).get("c") or []
        if sym in quotes and len(c) >= 3:
            quotes[sym]["streak"], quotes[sym]["streak_prev"] = streak(c)

    news = _load(RUN / "news_flags.json") if (RUN / "news_flags.json").exists() else {}
    opt = lambda name, default: json.load(open(RUN / name)) if (RUN / name).exists() else default
    spy = quotes["AMEX:SPY"]
    # 1 year of weekly bars per holding (RUNBOOK step 7c): used for "last bottom" and the 52-week low
    weekly = {}
    for f in sorted(glob.glob(str(RUN / "weekly_*.json"))):
        b = _load(f).get("bars", {})
        if b.get("t") and b.get("l"):
            weekly[re.sub(r"^weekly_|\.json$", "", Path(f).name)] = {"t": b["t"], "l": b["l"]}
    inp = {"date": os.environ.get("PORTFOLIO_DATE") or dt.date.today().isoformat(),   # override to replay a day
           "spy": {"close": spy["close"], "change": spy["change"], "p6m": spy["p6m"]},
           "qqq": ({k: quotes["NASDAQ:QQQ"][k] for k in ("close", "change", "p6m")}
                   if "NASDAQ:QQQ" in quotes else None),
           "symbol_map": smap,
           "industries": (json.load(open(RUN / "industries.json")) if (RUN / "industries.json").exists() else {}),
           "ideas": (json.load(open(RUN / "ideas.json")) if (RUN / "ideas.json").exists() else []),
           "early_ideas": (json.load(open(RUN / "early_ideas.json")) if (RUN / "early_ideas.json").exists() else []),
           "idea_flags": (json.load(open(RUN / "idea_flags.json")) if (RUN / "idea_flags.json").exists() else {}),
           "quotes": quotes, "watchlists": wl, "spec_high_since_start": highs, "news_flags": news,
           "weekly": weekly,
           "options": holdings.load_options(s), "positions_as_of": holdings.as_of(s),
           "earnings": opt("earnings.json", []), "events": opt("events.json", [])}
    missing = sorted({x for v in wl.values() for x in v} - set(quotes))
    json.dump(inp, open(RUN / "run_input.json", "w"), indent=1)
    print(f"run_input.json: {len(quotes)} quotes, {len(wl)} watchlists, {len(highs)} trailing highs; "
          f"{len(missing)} watchlist symbols without quotes")


if __name__ == "__main__":
    main()
