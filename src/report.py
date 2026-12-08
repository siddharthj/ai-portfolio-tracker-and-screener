"""Build the daily email from one input file. All decisions happen here.

Input  data/run/run_input.json (collected by the agent, see docs/RUNBOOK.md):
  date, spy{close, change, p6m}, symbol_map{BROKER_TICKER: EXCHANGE:TICKER},
  quotes{SYMBOL: {close, change, SMA50, SMA200, p1m, p6m, hi52, high_3m, low_3m}},
  watchlists{name: [SYMBOL, ...]},
  spec_high_since_start{SYMBOL: highest close since tracking began},
  news_flags{SYMBOL: [{category, title, link}]}   (blue-chip bad news only)
Plus   data/holdings/* (broker export) and data/run/classification.json
Output reports/email.html, reports/email.txt, reports/summary.json

"New today" is computed by re-scoring with yesterday's price
(close / (1 + change%)), so no state is kept between runs.
"""
from __future__ import annotations
import datetime as dt, html, json, os, re, sys
from pathlib import Path
import pandas as pd
import yaml
sys.path.insert(0, str(Path(__file__).parent))
from momentum import rate, early_signal
import holdings as holdings_mod


def _row(q: dict, price: float | None = None) -> pd.Series:
    r = dict(q)
    if price is not None:
        r["close"] = price
    return pd.Series(r)


def _prev(q: dict) -> float | None:
    if q.get("close") is None or q.get("change") is None:
        return None
    return q["close"] / (1 + q["change"] / 100)


MOM_ORDER = {"Strong down": 0, "Down": 1, "Neutral": 2, "Up": 3, "Strong up": 4, "New": 5}


def allocation(positions: list, hold: pd.DataFrame, inp: dict, cls: dict, s: dict) -> dict:
    """Portfolio value by sector bucket and by theme (shares x latest close)."""
    a = s.get("allocation", {})
    ind = inp.get("industries", {})
    to_bucket = {i: b for b, items in (a.get("sector_buckets") or {}).items() for i in items}
    shares = hold.groupby("symbol")["shares"].sum()
    rows = []
    for p in positions:
        sym = p["symbol"]
        value = float(shares.get(sym, 0)) * p["close"]
        if sym in (a.get("sector_overrides") or {}):
            bucket = a["sector_overrides"][sym]
        elif ind.get(sym):
            bucket = to_bucket.get(ind[sym], ind[sym])
        elif p["cls"] == "speculative":
            bucket = a.get("leveraged_etf_bucket", "Leveraged ETFs")
        else:
            bucket = a.get("fund_bucket", "Funds")
        rows.append((sym, bucket, value))
    total = sum(v for _, _, v in rows) or 1
    by = {}
    for sym, b, v in rows:
        d = by.setdefault(b, {"value": 0.0, "symbols": []})
        d["value"] += v; d["symbols"].append(sym)
    sectors = sorted(({"name": b, "pct": d["value"] / total, "value": d["value"],
                       "symbols": sorted(d["symbols"], key=lambda x: -dict((r[0], r[2]) for r in rows)[x])}
                      for b, d in by.items()), key=lambda x: -x["pct"])
    themes = []
    smap = inp.get("symbol_map", {})
    for name, wl_name in (a.get("themes") or {}).items():
        members = set(inp["watchlists"].get(wl_name, []))
        hit = [(sym, v) for sym, _, v in rows if smap.get(sym, sym) in members]
        themes.append({"name": name, "source": wl_name, "pct": sum(v for _, v in hit) / total,
                       "symbols": [x for x, _ in sorted(hit, key=lambda t: -t[1])]})
    limit = s["positions"].get("concentration_max_pct", 15) / 100
    big = sorted(((sym, v / total) for sym, _, v in rows if v / total > limit), key=lambda x: -x[1])
    return {"total": total, "sectors": sectors, "themes": themes,
            "concentrated": [{"symbol": x, "pct": p} for x, p in big], "concentration_limit": limit}


def last_bottom(t: list, lows: list, before: int = 2) -> tuple[float, int] | None:
    """Most recent weekly swing low in the bars given (about a year): a week whose low is below each of the
    `before` weeks ahead of it and not undercut by any later week. Returns (low, unix time of that week)."""
    n = len(lows)
    for i in range(n - 1, before - 1, -1):
        if all(lows[i] < lows[j] for j in range(i - before, i)) and all(lows[i] <= lows[j] for j in range(i + 1, n)):
            return lows[i], t[i]
    if not n:
        return None
    i = min(range(n), key=lambda k: lows[k])
    return lows[i], t[i]


def _index_rows(inp: dict, s: dict) -> list:
    """SPY and QQQ: price, today, distance from all-time high, rise from the last bottom, momentum."""
    kw = {k: s["momentum"][k] for k in ("near_high", "far_below_high", "strong_score") if k in s.get("momentum", {})}
    spy6 = inp["spy"].get("p6m")
    rows = []
    for tv in ("AMEX:SPY", "NASDAQ:QQQ"):
        d = inp["quotes"].get(tv)
        if not d or d.get("close") is None:
            continue
        t = tv.split(":")[1]
        w = inp.get("weekly", {}).get(t)
        b = last_bottom(w["t"], w["l"]) if w else None
        lab, score, _ = rate(_row(d), spy6, **kw)
        rows.append({"symbol": t, "close": d["close"], "change": d.get("change") or 0,
                     "from_ath": d["close"] / d["ath"] - 1 if d.get("ath") else None,
                     "from_bottom": d["close"] / b[0] - 1 if b else None,
                     "bottom_date": dt.datetime.fromtimestamp(b[1], dt.timezone.utc).date().isoformat() if b else None,
                     "score": score, "momentum": lab})
    return rows


def _quote_for(ticker: str, inp: dict) -> dict | None:
    q = inp["quotes"]
    tv = inp.get("symbol_map", {}).get(ticker)
    if tv in q:
        return q[tv]
    return next((v for k, v in q.items() if k.split(":")[-1] == ticker), None)


def _when(d: dt.date, today: dt.date) -> str:
    n = (d - today).days
    s = f"{d:%a %b} {d.day}"
    return s + (" (today)" if n == 0 else " (tomorrow)" if n == 1 else f" (in {n} days)" if n <= 7 else "")


def actions(inp: dict, hold: pd.DataFrame, cls: dict, s: dict, positions: list, alerts: list,
            alloc: dict, changes: list, wl: list, strong_down: list, wl_rows: list | None = None) -> dict:
    """Turn rules into: decisions due today (ranked by dollars), dated events ahead,
    momentum changes in holdings, and watchlist stocks that turned up."""
    rc = s["report"]
    try:
        today = dt.date.fromisoformat(inp["date"])
    except (TypeError, ValueError):
        today = dt.date.today()
    total = sum(p["value"] for p in positions) or 1.0
    for p in positions:
        p["weight"] = p["value"] / total
        w = inp.get("weekly", {}).get(p["symbol"])
        b = last_bottom(w["t"], w["l"]) if w else None
        p["bottom"] = b[0] if b else None
        p["bottom_date"] = dt.datetime.fromtimestamp(b[1], dt.timezone.utc).date().isoformat() if b else None
        p["from_bottom"] = (p["close"] / b[0] - 1) if b and b[0] else None
        p["low52"] = min(w["l"]) if w else None
    by_sym = {p["symbol"]: p for p in positions}
    day_usd = sum(p["day_usd"] for p in positions)
    material = rc.get("material_position_pct", 2) / 100
    atm = rc.get("at_the_money_pct", 1) / 100
    horizon = rc.get("coming_up_days", 30)
    decide, coming, notes = [], [], []

    # ---- options ----
    opts = []
    for o in inp.get("options", []):
        exp = dt.date.fromisoformat(o["expiry"])
        days = (exp - today).days
        if days < 0:
            notes.append(f"{o['underlying']} ${o['strike']:g} {o['kind']} expired {exp:%b} {exp.day} but is still in the positions file")
            continue
        q = _quote_for(o["underlying"], inp)
        px = q["close"] if q else None
        n = abs(o["contracts"]) * 100
        bought = o["contracts"] > 0
        itm = None if px is None else (px - o["strike"]) if o["kind"] == "call" else (o["strike"] - px)
        gap = None if px is None else (px - o["strike"]) / o["strike"]
        held = by_sym.get(o["underlying"], {}).get("shares", 0)
        name = (f"{o['underlying']} ${o['strike']:g} {o['kind']} ×{abs(o['contracts'])} "
                f"({'bought' if bought else 'sold'})")
        if px is None:
            state = "no price for the underlying today"
        elif abs(gap) < atm:
            state = f"at the money ({o['underlying']} ${px:,.2f}): could go either way"
        elif itm > 0:
            state = f"in the money by ${itm:,.2f} ({o['underlying']} ${px:,.2f})"
        else:
            state = f"out of the money: {o['underlying']} ${px:,.2f} is {abs(gap):.0%} {'below' if gap < 0 else 'above'} the strike"
        # what happens at expiry if nothing is done
        if px is not None and (itm > 0 or abs(gap) < atm):
            if bought and o["kind"] == "call":
                outcome = f"if exercised you buy {n:,} shares at ${o['strike']:g} (${n * o['strike']:,.0f})"
            elif bought:
                outcome = (f"if exercised {n:,} of your shares are sold at ${o['strike']:g}" if held >= n else
                           f"if exercised you become short {n - held:,.0f} {o['underlying']} at ${o['strike']:g}")
            elif o["kind"] == "call":
                outcome = (f"if assigned {n:,} of your shares are sold at ${o['strike']:g}" if held >= n else
                           f"if assigned you become short {n - held:,.0f} {o['underlying']} at ${o['strike']:g}")
            else:
                outcome = f"if assigned you buy {n:,} shares at ${o['strike']:g} (${n * o['strike']:,.0f})"
        else:
            outcome = "expires worthless if it stays out of the money"
        stake = (max(itm, 0) * n) if px is not None else 0
        rec = {**o, "date": exp, "days": days, "price": px, "itm": itm, "name": name, "state": state,
               "outcome": outcome, "stake": stake}
        opts.append(rec)
        live = px is not None and (itm > 0 or abs(gap) < atm)
        if days <= rc.get("decide_option_days", 5) and live:
            choices = ("sell to close before expiry, or let it be exercised" if bought else
                       "buy back or roll before expiry, or let it be assigned")
            decide.append({"kind": "option", "symbol": o["underlying"], "stake": stake, "expiry": o["expiry"],
                           "title": f"{name} expires {_when(exp, today)}",
                           "lines": [state[0].upper() + state[1:] + (f"; worth about ${stake:,.0f} at intrinsic value" if stake else "") + ".",
                                     "Left alone, it is normally exercised automatically at expiry: " + outcome + ".",
                                     "Choices: " + choices + "."],
                           "note": "From your latest positions file; ignore if already closed."})
        elif days <= horizon:
            coming.append({"date": exp, "title": f"{name} expires", "detail": state + (f"; {outcome}" if live else ""),
                           "weight": by_sym.get(o["underlying"], {}).get("weight")})

    # ---- blue chips / funds: serious news or a big one-day drop ----
    for a in alerts:
        p = by_sym.get(a["symbol"])
        if not p or a["cls"] == "speculative" or not a["why"]:
            continue
        decide.append({"kind": "news", "symbol": a["symbol"], "stake": p["value"],
                       "title": f"{a['symbol']}: {a['why'][0].split(':')[0]} · {p['weight']:.1%} of your money (${p['value']:,.0f})",
                       "lines": [w.split(": ", 1)[1] if ": " in w else w for w in a["why"]] +
                                [f"{p['change']:+.1f}% today · momentum {p['momentum']} ({p['score']:+d})"
                                 + (f" · {p['from_ath']:+.0%} from all-time high" if p["from_ath"] is not None else "")],
                       "note": "Your blue-chip rule: act only on serious news or an 8%+ drop. Read the story; did the reason you own it change?"})

    # ---- speculative: trailing stop / cost levels, one grouped card ----
    stops = sorted(({"symbol": a["symbol"], "value": by_sym[a["symbol"]]["value"], "new": a["new"],
                     "weight": by_sym[a["symbol"]]["weight"], "why": a["why"],
                     "off_high": (by_sym[a["symbol"]]["close"] / by_sym[a["symbol"]]["high_since_start"] - 1)
                     if by_sym[a["symbol"]].get("high_since_start") else None}
                    for a in alerts if a["cls"] == "speculative" and a["symbol"] in by_sym),
                   key=lambda x: -x["value"])
    decide.sort(key=lambda d: -d["stake"])

    # ---- dated events ----
    for e in inp.get("earnings", []):
        p = by_sym.get(e["symbol"])
        d = dt.date.fromisoformat(e["date"])
        if p and 0 <= (d - today).days <= horizon:
            when = {"amc": " after the close", "bmo": " before the open"}.get(e.get("hour"), "")
            coming.append({"date": d, "title": f"{e['symbol']} earnings{when}",
                           "detail": f"you are {p['vs_cost']:+.0%} vs cost" if p.get("vs_cost") is not None else "",
                           "weight": p["weight"]})
    for e in inp.get("events", []):
        d = dt.date.fromisoformat(e["date"])
        if d >= today:
            coming.append({"date": d, "title": e["title"], "detail": f"scheduled date ({e['symbol']})",
                           "weight": by_sym.get(e["symbol"], {}).get("weight")})
    if today.month == 12:
        losers = [p for p in positions if p.get("vs_cost") is not None and p["vs_cost"] < 0]
        loss = sum(p["value"] - p["value"] / (1 + p["vs_cost"]) for p in losers)
        coming.append({"date": dt.date(today.year, 12, 31), "title": "Tax year ends",
                       "detail": f"{len(losers)} positions are below cost: ${-loss:,.0f} unrealized loss "
                                 "(re-buying within 30 days triggers the wash-sale rule)", "weight": None})
    coming.sort(key=lambda c: c["date"])

    # ---- momentum changes in holdings; watchlist stocks that turned up ----
    held_changes = sorted(({"symbol": p["symbol"], "from": p["momentum_prev"], "to": p["momentum"],
                            "score": p["score"], "score_prev": p["score_prev"], "weight": p["weight"],
                            "up": p["score"] > p["score_prev"]}
                           for p in positions if p["momentum"] != p["momentum_prev"]), key=lambda c: -c["weight"])
    owned = {p["tv"] for p in positions}
    types = set(rc.get("watchlist_types", ["stock", "dr"]))
    NONSTOCK = r"^(TVC|CME|CBOT|NYMEX|COMEX|BINANCE|BYBIT|COINBASE|BSE|NSE|CBOE|AMEX)"
    pool = [w for w in (wl_rows or []) if w["full"] not in owned
            and (w["type"] in types if w.get("type") else not re.match(NONSTOCK, w["full"]))]
    for w in pool:
        if w["label"] != w["label_prev"] and w["label"] in ("Up", "Strong up") and w["score"] > w["score_prev"]:
            w["rank"], w["why"] = 0, f"Turned up today: {w['label_prev']} → {w['label']}"
        elif w["score"] > w["score_prev"] and w["score"] > 0:
            w["rank"], w["why"] = 1, f"Momentum improving: {w['score_prev']:+d} → {w['score']:+d}"
        else:
            w["rank"], w["why"] = 2, f"Strong momentum: {w['label']}"
    ups = sorted(pool, key=lambda w: (w["rank"], -w["score"], -(w.get("p1w") or 0)))

    as_of = inp.get("positions_as_of")
    age = (today - dt.date.fromisoformat(as_of)).days if as_of else None
    as_of_txt = f"{dt.date.fromisoformat(as_of):%b} {dt.date.fromisoformat(as_of).day}" if as_of else None
    return {"total": total, "day_usd": day_usd, "day_pct": day_usd / (total - day_usd) if total != day_usd else 0,
            "decide": decide, "stops": stops, "coming_up": coming, "options": opts, "option_notes": notes,
            "held_changes": held_changes, "watch_ups": ups[: rc.get("max_watchlist_ups", 5)],
            "material": material, "positions_as_of": as_of_txt, "max_watch": rc.get("max_watchlist_ups", 5), "positions_age_days": age,
            "weekly": today.weekday() == rc.get("weekly_day", 0),
            "vix": inp["quotes"].get("TVC:VIX"),
            "indexes": _index_rows(inp, s),
            "backdrop": {"holdings_down": sum(1 for p in positions if p["score"] < 0), "holdings": len(positions),
                         "watch_strong_down": len(strong_down), "watch": len(wl)}}


def analyse(inp: dict, hold: pd.DataFrame, cls: dict, s: dict) -> dict:
    mcfg, pcfg = s["momentum"], s["positions"]
    kw = {k: mcfg[k] for k in ("near_high", "far_below_high", "strong_score")}
    spy6 = inp["spy"]["p6m"]
    q = inp["quotes"]

    def tag(sym, price=None):
        d = q[sym]
        c = d["close"] if price is None else price
        if None in (c, d.get("high_3m"), d.get("low_3m")):
            return ""
        return early_signal(c, d["high_3m"], d["low_3m"], tuple(mcfg["early_down_pcts"]), tuple(mcfg["early_up_pcts"]))

    # ---- holdings ----
    alerts, quiet, under, positions = [], [], [], []
    trail = pcfg["speculative"]["trailing_stop_pct"] / 100
    drop = pcfg["blue_chip"]["one_day_drop_pct"]
    for _, h in hold.groupby("symbol", as_index=False).agg(
            shares=("shares", "sum"), cost=("cost_per_share", "mean")).iterrows():
        sym = h["symbol"]
        tv = inp.get("symbol_map", {}).get(sym, sym)   # broker ticker -> EXCHANGE:TICKER
        if tv not in q:
            alerts.append({"symbol": sym, "why": ["no price data today"], "cls": "?", "new": False})
            continue
        d = q[tv]; c = cls.get(sym, ["speculative", ["not classified yet"]])[0]
        why, new = [], False
        chg = d.get("change") or 0
        if c == "speculative":
            hi = inp["spec_high_since_start"].get(sym)
            if hi:
                level = hi * (1 - trail)
                if d["close"] <= level:
                    p = _prev(d)
                    new = p is not None and p > level
                    why.append(f"{d['close'] / hi - 1:+.1%} from its high since tracking began (${hi:,.2f}); "
                               f"trailing alert level ${level:,.2f}")
            if h["cost"] and h["cost"] > 0:
                fc = d["close"] / h["cost"] - 1
                p = _prev(d)
                fc_y = p / h["cost"] - 1 if p else fc
                # alert only on the day a level is crossed; otherwise it goes in the
                # one-line "under water" summary instead of repeating every day
                crossed = [x for x in pcfg["alert_from_cost_pct"] if fc * 100 <= x < fc_y * 100]
                if crossed:
                    why.append(f"crossed {min(crossed)}% vs your cost (${h['cost']:,.2f}); now {fc:+.0%}")
                    new = True
                if fc < 0:
                    under.append((sym, fc))
        else:  # blue_chip or fund: quiet unless a big drop or (blue chip) serious news
            if chg <= -drop:
                why.append(f"down {chg:.1f}% today"); new = True
            for n in (inp.get("news_flags", {}).get(sym) or []) if c == "blue_chip" else []:
                why.append(f"{n['category'].replace('_', ' ')}: {n['title']}"); new = True
        lab, score, _ = rate(_row(d), spy6, **kw)
        p_y = _prev(d)
        lab_y, score_y, _ = rate(_row(d, p_y), spy6, **kw) if p_y else (lab, score, "")
        reasons = " ".join(cls.get(sym, [None, []])[1] or [])
        lev = "leveraged" in reasons or "inverse" in reasons
        hi = inp["spec_high_since_start"].get(sym) if c == "speculative" else None
        rec = {"symbol": sym, "cls": c, "close": d["close"], "change": chg, "momentum": lab,
               "score": score, "tag": tag(tv), "why": why, "new": new,
               "vs_cost": (d["close"] / h["cost"] - 1) if h["cost"] else None,
               "off_3m_high": (d["close"] / d["high_3m"] - 1) if d.get("high_3m") else None,
               "to_stop": (d["close"] / (hi * (1 - trail)) - 1) if hi else None,
               "momentum_prev": lab_y, "score_prev": score_y, "leveraged": lev, "tv": tv,
               "shares": float(h["shares"]), "value": float(h["shares"]) * d["close"],
               "day_usd": float(h["shares"]) * (d["close"] - p_y) if p_y else 0.0,
               "from_ath": None if lev or not d.get("ath") else d["close"] / d["ath"] - 1,
               "above200": (d["close"] > d["SMA200"]) if d.get("SMA200") else None,
               "p1w": d.get("p1w"), "p1m": d.get("p1m"), "ath": d.get("ath"),
               "high_since_start": hi}
        positions.append(rec)
        (alerts if why else quiet).append(rec)
    alerts.sort(key=lambda r: (not r["new"], r["change"]))

    # ---- watchlists: only what changed today, plus the strong lists ----
    wl = sorted({x for lst in inp["watchlists"].values() for x in lst if x in q})
    changes, strong_up, strong_down, big_week, wl_rows = [], [], [], [], []
    for sym in wl:
        d = q[sym]
        lab, score, why = rate(_row(d), spy6, **kw)
        p = _prev(d)
        lab_y = rate(_row(d, p), spy6, **kw)[0] if p else lab
        t, t_y = tag(sym), (tag(sym, p) if p else "")
        short = sym.split(":")[-1]
        if lab != lab_y:
            changes.append({"symbol": short, "kind": "rating", "from": lab_y, "to": lab, "score": score,
                            "full": sym, "type": d.get("type"), "p1w": d.get("p1w"), "p1m": d.get("p1m"),
                            "from_ath": (d["close"] / d["ath"] - 1) if d.get("ath") else None,
                            "change": d["change"], "up": score > rate(_row(d, p), spy6, **kw)[1]})
        if t and t.split(":")[0] != (t_y.split(":")[0] if t_y else ""):
            changes.append({"symbol": short, "kind": "early", "text": t, "change": d["change"],
                            "up": t.upper().startswith("UP")})
        n, n_y = d.get("streak") or 0, d.get("streak_prev") or 0
        if abs(n) >= mcfg["streak_days"] and abs(n_y) < mcfg["streak_days"]:
            changes.append({"symbol": short, "kind": "streak", "change": d["change"], "up": n > 0,
                            "text": f"{abs(n)} {'up' if n > 0 else 'down'} days in a row"})
        if d.get("p1w") is not None and abs(d["p1w"]) >= mcfg["week_move_pct"]:
            big_week.append((short, d["p1w"]))
        if p:
            sc_y = rate(_row(d, p), spy6, **kw)[1]
            wl_rows.append({"symbol": short, "full": sym, "type": d.get("type"), "score": score, "score_prev": sc_y,
                            "label": lab, "label_prev": lab_y, "change": d.get("change"), "p1w": d.get("p1w"),
                            "p1m": d.get("p1m"), "from_ath": (d["close"] / d["ath"] - 1) if d.get("ath") else None})
        if lab == "Strong up":
            strong_up.append(short)
        elif lab == "Strong down":
            strong_down.append(short)
    under.sort(key=lambda x: x[1])
    alloc = allocation(positions, hold, inp, cls, s)
    big_week.sort(key=lambda x: -abs(x[1]))      # biggest moves first, either direction
    flags = inp.get("idea_flags", {})               # e.g. {"IPAR": "pending acquisition: <headline>"}
    ideas = [i for i in inp.get("ideas", []) if i["symbol"] not in flags][: s["report"]["max_long_ideas"]]
    early = [i for i in inp.get("early_ideas", []) if i["symbol"] not in flags][: s["report"].get("max_early_ideas", 5)]
    extra = actions(inp, hold, cls, s, positions, alerts, alloc, changes, wl, strong_down, wl_rows)
    return {**extra, "date": inp["date"], "spy": inp["spy"], "qqq": inp.get("qqq"), "alerts": alerts, "quiet": quiet,
            "big_week": [f"{sym} {w:+.0f}%" for sym, w in big_week],
            "allocation": alloc, "ideas": ideas, "early_ideas": early,
            "ideas_dropped": [f"{k} ({v})" for k, v in inp.get("idea_flags", {}).items()],
            "under_water": [f"{sym} {fc:+.0%}" for sym, fc in under],
            # table order uses only visible columns: alerts first, then momentum
            # (Strong down -> Strong up), then the biggest fall from the 3-month high
            "positions": sorted(positions, key=lambda r: (
                not r["why"], MOM_ORDER.get(r["momentum"], 9),
                r["off_3m_high"] if r["off_3m_high"] is not None else 0)),
            "changes": changes, "strong_up": strong_up, "strong_down": strong_down,
            "watchlist_count": len(wl)}


GREEN, RED, AMBER, GREY, INK = "#1a7f37", "#cf222e", "#9a6700", "#6e7781", "#1f2328"
CLS_LABEL = {"speculative": ("Spec", AMBER), "blue_chip": ("Blue chip", "#0969da"), "fund": ("Fund", GREY)}


def _pill(text, bg, fg):
    return (f"<span style='display:inline-block;padding:2px 8px;border-radius:10px;background:{bg};"
            f"color:{fg};font-size:12px;font-weight:600;white-space:nowrap'>{html.escape(text)}</span>")


def _pct(x, digits=0, color=True):
    if x is None:
        return "<span style='color:#aaa'>—</span>"
    col = (GREEN if x > 0 else RED if x < 0 else GREY) if color else "#57606a"
    return f"<span style='color:{col}'>{'+' if x > 0 else '−' if x < 0 else ''}{abs(x) * 100:.{digits}f}%</span>"


def _usd(x, sign=False):
    t = f"${abs(x):,.0f}"
    return (("+" if x >= 0 else "−") + t) if sign else t


def _usd_html(x):
    return f"<span style='color:{GREEN if x >= 0 else RED}'>{_usd(x, True)}</span>"


def _mom(score: int) -> str:
    """Momentum score -5..+5 as arrows: two arrows = strong (|score| >= 3)."""
    arrow = "▲▲" if score >= 3 else "▲" if score >= 1 else "▼▼" if score <= -3 else "▼" if score <= -1 else "–"
    return f"{arrow} {'+' if score > 0 else '−' if score < 0 else ''}{abs(score)}"


def _mom_html(p: dict) -> str:
    col = GREEN if p["score"] > 0 else RED if p["score"] < 0 else GREY
    was = (f"<div style='font-size:11px;color:{GREY}'>was {'+' if p['score_prev'] > 0 else '−' if p['score_prev'] < 0 else ''}"
           f"{abs(p['score_prev'])}</div>") if p.get("score_prev") is not None and p["score_prev"] != p["score"] else ""
    return f"<span style='color:{col};white-space:nowrap'>{_mom(p['score'])}</span>{was}"


def _date(x: str) -> dt.date:
    try:
        return dt.date.fromisoformat(x)
    except (TypeError, ValueError):
        return dt.date.today()


def _subject(r: dict) -> str:
    d = _date(r["date"])
    n = len(r["decide"]) + (1 if r["stops"] else 0)
    # name the nearest hard deadline in the subject; the body stays ranked by dollars
    opts = sorted((d for d in r["decide"] if d["kind"] == "option"), key=lambda d: d["expiry"])
    lead = opts[0] if opts else (r["decide"][0] if r["decide"] else None)
    hint = ""
    if lead and lead["kind"] == "option":
        hint = f" ({lead['symbol']} option expires {dt.date.fromisoformat(lead['expiry']):%a})"
    elif lead:
        hint = f" ({lead['symbol']} news)"
    head = f"{n} to decide{hint}" if n else "nothing to decide"
    spy = r["spy"]["change"]
    return f"Market {d:%b} {d.day} · S&P 500 {spy:+.1f}% · {head}"


def _index_table(rows: list, grey: str) -> str:
    if not rows:
        return ""
    th = f"padding:4px 4px;font-size:11px;color:{grey};text-transform:uppercase;letter-spacing:.03em;text-align:right"
    td = "padding:4px 4px;font-size:13px;text-align:right;white-space:nowrap;vertical-align:top"
    out = [f"<table style='border-collapse:collapse;width:100%;margin-top:8px'><tr><th style='{th};text-align:left'></th>"
           f"<th style='{th}'>Price</th><th style='{th}'>From ATH</th><th style='{th}'>Off bottom</th><th style='{th}'>Mom.</th></tr>"]
    for x in rows:
        bd = _date(x["bottom_date"]) if x.get("bottom_date") else None
        out.append(f"<tr><td style='{td};text-align:left'><b>{x['symbol']}</b></td><td style='{td}'>{x['close']:,.2f}</td>"
                   f"<td style='{td}'>{_pct(x['from_ath'], 1, color=False)}</td>"
                   f"<td style='{td}'>{_pct(x['from_bottom'], 1)}"
                   + (f"<div style='font-size:11px;color:{grey}'>{bd:%b} {bd.day}</div>" if bd else "") + "</td>"
                   f"<td style='{td}'>{_mom_html({'score': x['score']})}</td></tr>")
    return "".join(out) + "</table>"


def render(r: dict) -> tuple[str, str, str]:
    e = html.escape
    subject = _subject(r)
    today = _date(r["date"])
    TD = "padding:8px 4px;border-bottom:1px solid #eaecef;font-size:13px;vertical-align:top"
    NUM = TD + ";text-align:right;white-space:nowrap"
    TH = (f"padding:6px 4px;font-size:11px;color:{GREY};text-transform:uppercase;letter-spacing:.03em;"
          "border-bottom:1px solid #d0d7de;text-align:left")
    H2 = "font-size:17px;margin:26px 0 4px"
    SUB = f"font-size:12px;color:{GREY};margin-bottom:8px"
    H = [f"<div style='font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:640px;margin:0 auto;"
         f"color:{INK};line-height:1.45'>"]

    # header: the market first, no portfolio numbers
    spy, qqq, vix = r["spy"], r.get("qqq"), r.get("vix")
    mkt = f"S&amp;P 500 {_pct(spy['change'] / 100, 1)}" + (f" · Nasdaq 100 {_pct(qqq['change'] / 100, 1)}" if qqq else "")
    if vix and vix.get("close") is not None:
        mkt += f" · VIX {vix['close']:.1f} <span style='color:{GREY}'>({'+' if vix['change'] >= 0 else '−'}{abs(vix['change']):.0f}%)</span>"
    pos_all = r["positions"]
    up_today = sum(1 for p in pos_all if p["change"] > 0)
    pos_mom = sum(1 for p in pos_all if p["score"] > 0)
    n_dec = len(r["decide"]) + (1 if r["stops"] else 0)
    H.append(f"<div style='padding:16px 18px;background:#f6f8fa;border-radius:10px'>"
             f"<div style='font-size:12px;color:{GREY}'>{today:%a %b} {today.day} · midday check, about an hour before the close</div>"
             f"<div style='font-size:20px;font-weight:700;margin-top:4px'>{mkt}</div>"
             + _index_table(r.get("indexes", []), GREY) +
             f"<div style='font-size:13px;color:#57606a;margin-top:4px'>Your {len(pos_all)} stocks: <b>{up_today}</b> up today · "
             f"<b>{pos_mom}</b> with positive momentum"
             + (f" · <b style='color:{RED}'>{n_dec} to decide</b> below" if n_dec else " · nothing to decide") + "</div>")
    if r.get("positions_age_days") and r["positions_age_days"] >= 2:
        H.append(f"<div style='font-size:12px;color:{AMBER};margin-top:8px'>⚠ Positions come from your "
                 f"{e(r['positions_as_of'])} export ({r['positions_age_days']} days old). Upload a new one to keep this accurate.</div>")
    for n in r.get("option_notes", []):
        H.append(f"<div style='font-size:12px;color:{AMBER};margin-top:4px'>⚠ {e(n)}.</div>")
    H.append("</div>")

    # 1) decide today
    H.append(f"<h2 style='{H2}'>Decide today <span style='color:{GREY};font-weight:400'>· {n_dec}</span></h2>")
    if not n_dec:
        H.append(f"<div style='border-left:4px solid {GREEN};background:#f6fff8;padding:10px 14px;border-radius:6px;"
                 "font-size:14px'>Nothing to decide today. None of your rules triggered.</div>")
    else:
        H.append(f"<div style='{SUB}'>Ranked by dollars at stake. Each item is a rule you set that has triggered.</div>")
    for d in r["decide"]:
        H.append(f"<div style='border-left:4px solid {RED};background:#fff8f7;padding:10px 14px;margin:8px 0;border-radius:6px'>"
                 f"<div style='font-weight:600;font-size:14px'>{e(d['title'])}</div>"
                 + "".join(f"<div style='font-size:13px;margin-top:3px'>{e(l)}</div>" for l in d["lines"])
                 + f"<div style='font-size:12px;color:{GREY};margin-top:5px'>{e(d['note'])}</div></div>")
    if r["stops"]:
        v = sum(x["value"] for x in r["stops"])
        nn = sum(1 for x in r["stops"] if x["new"])
        rows = "".join(
            f"<tr><td style='padding:2px 12px 2px 0;font-size:13px;white-space:nowrap'><b>{e(x['symbol'])}</b>"
            + (f" <span style='color:{RED};font-size:11px'>NEW</span>" if x["new"] else "") + "</td>"
            f"<td style='padding:2px 12px 2px 0;font-size:13px;text-align:right'>{_usd(x['value'])}</td>"
            f"<td style='padding:2px 0;font-size:13px;text-align:right'>{_pct(x['off_high'], 1)}</td></tr>"
            for x in r["stops"])
        H.append(f"<div style='border-left:4px solid #d4a72c;background:#fffbea;padding:10px 14px;margin:8px 0;border-radius:6px'>"
                 f"<div style='font-weight:600;font-size:14px'>{len(r['stops'])} speculative positions are past your alert level"
                 f" · {_usd(v)} ({v / r['total']:.1%})</div>"
                 f"<div style='font-size:12px;color:{GREY};margin-top:2px'>{nn} new today · % = fall from the highest close "
                 f"since tracking began (alert at −5%, or a −5%/−10% cost level crossed)</div>"
                 f"<table style='border-collapse:collapse;margin-top:4px'>{rows}</table>"
                 f"<div style='font-size:12px;color:{GREY};margin-top:5px'>Sell, or accept the drop and reset the alert.</div></div>")

    # 2) coming up
    if r["coming_up"]:
        H.append(f"<h2 style='{H2}'>Coming up</h2><div style='{SUB}'>Option expiries, earnings and dates that affect your money.</div>"
                 "<table style='border-collapse:collapse;width:100%'>")
        for c in r["coming_up"]:
            H.append(f"<tr><td style='{TD};white-space:nowrap;color:{GREY};width:88px'>{c['date']:%a %b} {c['date'].day}</td>"
                     f"<td style='{TD}'><b>{e(c['title'])}</b><br><span style='color:#57606a'>{e(c['detail'])}</span></td>"
                     f"<td style='{TD};text-align:right;color:{GREY};white-space:nowrap'>"
                     + (f"{c['weight']:.1%}" if c.get("weight") else "") + "</td></tr>")
        H.append("</table>")

    # 0) your stocks, market view: where each one stands (no money)
    mv = sorted(pos_all, key=lambda p: (-p["score"], -(p["from_bottom"] or 0)))
    H.append(f"<h2 style='{H2}'>Momentum list: your stocks</h2><div style='{SUB}'>Strongest momentum first. "
             "<b>From ATH</b> = below the all-time high. <b>Off bottom</b> = above the last bottom of the past year "
             "(most recent weekly low not undercut since), with its date. Mom. = momentum, −5 to +5; ▲▲/▼▼ = strong.</div>")
    THm = TH.replace("padding:6px", "padding:6px 4px")
    H.append(f"<table style='border-collapse:collapse;width:100%'><tr><th style='{THm}'>Stock</th>"
             f"<th style='{THm};text-align:right'>Price</th><th style='{THm};text-align:right'>Today</th>"
             f"<th style='{THm};text-align:right'>From ATH</th><th style='{THm};text-align:right'>Off bottom</th>"
             f"<th style='{THm};text-align:right'>Mom.</th></tr>")
    TDm = "padding:7px 4px;border-bottom:1px solid #eaecef;font-size:13px;vertical-align:top"
    NUMm = TDm + ";text-align:right;white-space:nowrap"
    THm = TH.replace("padding:6px", "padding:6px 4px")
    for p in mv:
        bd = _date(p["bottom_date"]) if p.get("bottom_date") else None
        bcell = (f"{_pct(p['from_bottom'])}<div style='font-size:11px;color:{GREY}'>{bd:%b} {bd.day}</div>"
                 if bd else _pct(None))
        H.append(f"<tr><td style='{TDm};white-space:nowrap'><b>{e(p['symbol'])}</b></td>"
                 f"<td style='{NUMm}'>{p['close']:,.2f}</td>"
                 f"<td style='{NUMm}'>{_pct(p['change'] / 100, 1)}</td>"
                 f"<td style='{NUMm}'>{_pct(p['from_ath'], color=False)}</td>"
                 f"<td style='{NUMm}'>{bcell}</td>"
                 f"<td style='{NUMm}'>{_mom_html(p)}</td></tr>")
    H.append("</table>")
    if r["held_changes"]:
        H.append(f"<div style='font-size:13px;margin-top:10px'><b>Momentum changed today:</b> "
                 + " · ".join(f"<span style='color:{GREEN if c['up'] else RED}'>{'▲' if c['up'] else '▼'}</span> "
                              f"<b>{e(c['symbol'])}</b> {e(c['from'])} → {e(c['to'])}" for c in r["held_changes"]) + "</div>")

    # 4) watchlist: always up to N stocks you don't own, best first
    if r["watch_ups"]:
        H.append(f"<h2 style='{H2}'>Watchlist: top {len(r['watch_ups'])}</h2><div style='{SUB}'>Stocks you don't own on "
                 "your watchlists. First those that turned up today, then those whose momentum improved today, then the "
                 "strongest momentum.</div>"
                 f"<table style='border-collapse:collapse;width:100%'><tr><th style='{TH}'>Stock</th>"
                 f"<th style='{TH};text-align:right'>Today</th><th style='{TH};text-align:right'>1W</th>"
                 f"<th style='{TH};text-align:right'>From ATH</th><th style='{TH};text-align:right'>Mom.</th></tr>")
        for c in r["watch_ups"]:
            H.append(f"<tr><td style='{TD}'><b>{e(c['symbol'])}</b><div style='font-size:11px;color:{GREY}'>{e(c['why'])}</div></td>"
                     f"<td style='{NUM}'>{_pct((c.get('change') or 0) / 100, 1)}</td>"
                     f"<td style='{NUM}'>{_pct((c.get('p1w') or 0) / 100)}</td>"
                     f"<td style='{NUM}'>{_pct(c.get('from_ath'), color=False)}</td>"
                     f"<td style='{NUM}'>{_mom_html(c)}</td></tr>")
        H.append("</table>")
    b = r["backdrop"]
    H.append(f"<div style='font-size:13px;color:#57606a;margin-top:12px'>Backdrop: {b['holdings_down']} of your "
             f"{b['holdings']} holdings have negative momentum; {b['watch_strong_down']} of {b['watch']} watchlist symbols "
             "are in strong downtrends.</div>")

    # 3) positions: biggest first, momentum kept
    pos = sorted(r["positions"], key=lambda p: -p["value"])
    big = [p for p in pos if p["weight"] >= r["material"]]
    small = [p for p in pos if p["weight"] < r["material"]]
    H.append(f"<h2 style='{H2}'>Your positions</h2><div style='font-size:14px;margin-bottom:4px'><b>{_usd(r['total'])}</b> "
             f"{_usd_html(r['day_usd'])} today ({_pct(r['day_pct'], 2)}) <span style='color:{GREY};font-size:12px'>"
             f"stocks and ETFs only, options not included</span></div><div style='{SUB}'>{len(big)} positions of "
             f"{r['material'] * 100:.0f}%+ hold {sum(p['weight'] for p in big):.0%} of your money. Momentum: score −5 to +5 "
             "from 5 checks (50- and 200-day averages, 6 months vs S&amp;P 500, 52-week high); ▲▲/▼▼ = strong.</div>")
    H.append(f"<table style='border-collapse:collapse;width:100%'><tr><th style='{TH}'>Stock</th>"
             f"<th style='{TH};text-align:right'>Value</th><th style='{TH};text-align:right'>Today</th>"
             f"<th style='{TH};text-align:right'>vs cost</th><th style='{TH};text-align:right'>From ATH</th>"
             f"<th style='{TH};text-align:right'>Mom.</th></tr>")
    for p in big:
        H.append(f"<tr><td style='{TD};white-space:nowrap'><b>{e(p['symbol'])}</b> <span style='color:{GREY};font-size:12px'>"
                 f"{p['weight']:.0%}</span></td>"
                 f"<td style='{NUM}'>{_usd(p['value'])}</td>"
                 f"<td style='{NUM}'>{_usd_html(p['day_usd'])}</td>"
                 f"<td style='{NUM}'>{_pct(p['vs_cost'])}</td>"
                 f"<td style='{NUM}'>{_pct(p['from_ath'], color=False)}</td>"
                 f"<td style='{NUM}'>{_mom_html(p)}</td></tr>")
    if small:
        sv, sd = sum(p["value"] for p in small), sum(p["day_usd"] for p in small)
        H.append(f"<tr><td style='{TD};color:#57606a' colspan='6'>+ {len(small)} smaller positions · {_usd(sv)} "
                 f"({sv / r['total']:.0%}) · {_usd_html(sd)} today · {sum(1 for p in small if p['score'] > 0)} of "
                 f"{len(small)} with positive momentum</td></tr>")
    H.append("</table>")
    lev = [p["symbol"] for p in pos if p.get("leveraged")]
    if lev:
        H.append(f"<div style='font-size:12px;color:{GREY};margin-top:6px'>No all-time high for leveraged ETFs "
                 f"({e(', '.join(lev))}): daily resets and reverse splits make it meaningless.</div>")
    # 5) weekly: where the money is
    al = r["allocation"]
    if r.get("weekly"):
        H.append(f"<h2 style='{H2}'>Weekly: where your money is</h2><div style='{SUB}'>Shown on Mondays.</div>")
        for t in al["themes"]:
            H.append(f"<div style='font-size:13px;margin:2px 0 8px'>{_pill(t['name'] + ' theme', '#ddf4ff', '#0969da')} "
                     f"<b>{t['pct'] * 100:.0f}%</b> of your money <span style='color:{GREY}'>(on your \"{e(t['source'])}\" "
                     f"watchlist: {e(', '.join(t['symbols']) or 'none')})</span></div>")
        for c in al["concentrated"]:
            H.append(f"<div style='font-size:13px;margin:2px 0 8px'>{_pill('Concentration', '#fff8c5', AMBER)} "
                     f"<b>{e(c['symbol'])}</b> is <b>{c['pct'] * 100:.0f}%</b> of your money "
                     f"<span style='color:{GREY}'>(your limit: {al['concentration_limit'] * 100:.0f}%)</span></div>")
        H.append("<table style='border-collapse:collapse;width:100%'>")
        for sct in al["sectors"]:
            w = max(1, round(sct["pct"] * 100))
            H.append(f"<tr><td style='padding:4px 8px 4px 0;font-size:13px;width:140px;white-space:nowrap'>{e(sct['name'])}</td>"
                     f"<td style='padding:4px 0;width:40%'><div style='background:#0969da;opacity:.85;height:12px;"
                     f"border-radius:3px;width:{w}%'></div></td>"
                     f"<td style='padding:4px 8px;font-size:13px;text-align:right;width:40px'><b>{sct['pct'] * 100:.0f}%</b></td>"
                     f"<td style='padding:4px 0;font-size:12px;color:{GREY}'>{e(', '.join(sct['symbols']))}</td></tr>")
        H.append("</table>")
    if r.get("ideas") or r.get("early_ideas"):
        H.append(f"<h2 style='{H2}'>New ideas</h2><div style='{SUB}'>Whole US market, $2B+, not on your lists.</div>")
        for i in (r.get("ideas") or []) + (r.get("early_ideas") or []):
            H.append(f"<div style='font-size:13px;margin:3px 0'><b>{e(i['symbol'])}</b> "
                     f"<span style='color:{GREY}'>{e(i['name'][:28])} · {e(i['industry'])} · ${i['cap_b']:,.0f}B</span></div>")
    H.append(f"<p style='color:#8c959f;font-size:11px;margin-top:22px;border-top:1px solid #eaecef;padding-top:10px'>"
             f"{r['watchlist_count']} watchlist symbols checked. This email flags rules you set in config/settings.yaml; "
             "it does not recommend trades. Allocation and concentration appear on Mondays.</p></div>")

    # plain-text version
    T = [subject, "", f"S&P 500 {spy['change']:+.1f}%" + (f"  Nasdaq 100 {qqq['change']:+.1f}%" if qqq else "")
         + (f"  VIX {vix['close']:.1f}" if vix and vix.get("close") is not None else ""),
         f"Your {len(pos_all)} stocks: {up_today} up today, {pos_mom} with positive momentum, {n_dec} to decide"]
    for x in r.get("indexes", []):
        pc = lambda v: "—" if v is None else f"{v * 100:+.1f}%"
        T.append(f"{x['symbol']:4} {x['close']:,.2f}  from ATH {pc(x['from_ath'])}  off bottom {pc(x['from_bottom'])}"
                 + (f" ({_date(x['bottom_date']):%b} {_date(x['bottom_date']).day})" if x.get("bottom_date") else "")
                 + f"  momentum {_mom(x['score'])}")
    if r.get("positions_age_days") and r["positions_age_days"] >= 2:
        T.append(f"! Positions from your {r['positions_as_of']} export ({r['positions_age_days']} days old).")
    T += [f"! {n}." for n in r.get("option_notes", [])]
    T += ["", f"DECIDE TODAY ({n_dec})"]
    if not n_dec:
        T.append("Nothing to decide today.")
    for d in r["decide"]:
        T += [f"- {d['title']}"] + [f"    {l}" for l in d["lines"]] + [f"    {d['note']}"]
    if r["stops"]:
        T.append(f"- {len(r['stops'])} speculative positions past your alert level:")
        T += [f"    {x['symbol']:6}{_usd(x['value']):>10}  {(x['off_high'] or 0) * 100:+.1f}%{'  NEW' if x['new'] else ''}"
              for x in r["stops"]]
    if r["coming_up"]:
        T += ["", "COMING UP"] + [f"- {c['date']:%a %b %d}: {c['title']}. {c['detail']}" for c in r["coming_up"]]
    T += ["", "MOMENTUM LIST: YOUR STOCKS (strongest first)",
          f"{'Stock':7}{'Price':>10}{'Today':>8}{'ATH':>7}{'Off bottom':>12}  Momentum"]
    for p in mv:
        bd = _date(p["bottom_date"]) if p.get("bottom_date") else None
        pc = lambda x: "—" if x is None else f"{x * 100:+.0f}%"
        when = f" {bd:%b} {bd.day}" if bd else ""
        T.append(f"{p['symbol']:7}{p['close']:>10,.2f}{p['change']:>+7.1f}%{pc(p['from_ath']):>7}"
                 f"{pc(p['from_bottom']):>6}{when:>7}  {_mom(p['score'])}")
    if r["held_changes"]:
        T.append("Momentum changed today: " + "; ".join(f"{c['symbol']} {c['from']} -> {c['to']}" for c in r["held_changes"]))
    if r["watch_ups"]:
        T += ["", f"WATCHLIST: TOP {len(r['watch_ups'])}"] + [f"- {c['symbol']}: {c['why']} ({_mom(c['score'])}, "
                                                              f"{(c.get('change') or 0):+.1f}% today)" for c in r["watch_ups"]]
    T.append(f"Backdrop: {b['holdings_down']} of {b['holdings']} holdings with negative momentum.")
    T += ["", f"YOUR POSITIONS: {_usd(r['total'])}  {_usd(r['day_usd'], True)} today ({r['day_pct'] * 100:+.2f}%)", f"{'Stock':7}{'Weight':>7}{'Value':>11}{'Today':>9}{'vs cost':>9}{'ATH':>7}  Momentum"]
    fmt = lambda x: "—" if x is None else f"{x * 100:+.0f}%"
    for p in big:
        T.append(f"{p['symbol']:7}{p['weight'] * 100:6.0f}%{_usd(p['value']):>11}{_usd(p['day_usd'], True):>9}"
                 f"{fmt(p['vs_cost']):>9}{fmt(p['from_ath']):>7}  {_mom(p['score'])}"
                 + (f" (was {p['score_prev']:+d})" if p["score_prev"] != p["score"] else ""))
    if small:
        T.append(f"+ {len(small)} smaller positions: {', '.join(p['symbol'] for p in small)}")
    if r.get("weekly"):
        T += ["", "WEEKLY: WHERE YOUR MONEY IS"]
        T += [f"{t['name']} theme: {t['pct'] * 100:.0f}%" for t in al["themes"]]
        T += [f"{c['symbol']} is {c['pct'] * 100:.0f}% (limit {al['concentration_limit'] * 100:.0f}%)" for c in al["concentrated"]]
        T += [f"{x['name']:18}{x['pct'] * 100:5.0f}%  {', '.join(x['symbols'])}" for x in al["sectors"]]
    return subject, "\n".join(H), "\n".join(T)


def main() -> None:
    import config
    s = config.load()
    inp = json.load(open("data/run/run_input.json"))
    hold, log = holdings_mod.load(s)
    cls = {k: v for k, v in json.load(open("data/run/classification.json")).items()}
    r = analyse(inp, hold, cls, s)
    subject, h, t = render(r)
    Path("reports").mkdir(exist_ok=True)
    Path("reports/email.html").write_text(h); Path("reports/email.txt").write_text(t)
    to = [a.strip() for a in os.environ.get("REPORT_EMAILS", "").split(",") if a.strip()]
    if not to:
        print("warning: REPORT_EMAILS is not set in .env; summary.json has no recipients")
    json.dump({"subject": subject, "to": to, **r, "holdings_log": log},
              open("reports/summary.json", "w"), indent=1, default=str)
    print(subject)


if __name__ == "__main__":
    main()
