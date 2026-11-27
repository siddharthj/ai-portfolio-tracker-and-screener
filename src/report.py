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
import html, json, os, sys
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
        hi = inp["spec_high_since_start"].get(sym) if c == "speculative" else None
        rec = {"symbol": sym, "cls": c, "close": d["close"], "change": chg, "momentum": lab,
               "score": score, "tag": tag(tv), "why": why, "new": new,
               "vs_cost": (d["close"] / h["cost"] - 1) if h["cost"] else None,
               "off_3m_high": (d["close"] / d["high_3m"] - 1) if d.get("high_3m") else None,
               "to_stop": (d["close"] / (hi * (1 - trail)) - 1) if hi else None}
        positions.append(rec)
        (alerts if why else quiet).append(rec)
    alerts.sort(key=lambda r: (not r["new"], r["change"]))

    # ---- watchlists: only what changed today, plus the strong lists ----
    wl = sorted({x for lst in inp["watchlists"].values() for x in lst if x in q})
    changes, strong_up, strong_down, big_week = [], [], [], []
    for sym in wl:
        d = q[sym]
        lab, score, why = rate(_row(d), spy6, **kw)
        p = _prev(d)
        lab_y = rate(_row(d, p), spy6, **kw)[0] if p else lab
        t, t_y = tag(sym), (tag(sym, p) if p else "")
        short = sym.split(":")[-1]
        if lab != lab_y:
            changes.append({"symbol": short, "kind": "rating", "from": lab_y, "to": lab,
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
    return {"date": inp["date"], "spy": inp["spy"], "qqq": inp.get("qqq"), "alerts": alerts, "quiet": quiet,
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
MOM_COLOR = {"Strong up": ("#dafbe1", GREEN), "Up": ("#eef9f0", GREEN), "Neutral": ("#f3f4f6", GREY),
             "Down": ("#fff1f0", RED), "Strong down": ("#ffebe9", RED), "New": ("#f3f4f6", GREY)}
CLS_LABEL = {"speculative": ("Spec", AMBER), "blue_chip": ("Blue chip", "#0969da"), "fund": ("Fund", GREY)}


def _pill(text, bg, fg):
    return (f"<span style='display:inline-block;padding:2px 8px;border-radius:10px;background:{bg};"
            f"color:{fg};font-size:12px;font-weight:600;white-space:nowrap'>{html.escape(text)}</span>")


def _pct(x, digits=0):
    if x is None:
        return "<span style='color:#aaa'>–</span>"
    col = GREEN if x > 0 else RED if x < 0 else GREY
    return f"<span style='color:{col}'>{x * 100:+.{digits}f}%</span>"


def _change_text(c):
    if c["kind"] == "rating":
        return f"{c['symbol']}: {c['from']} → {c['to']} ({c['change']:+.1f}% today)"
    return f"{c['symbol']}: {c['text']} ({c['change']:+.1f}% today)"


def render(r: dict) -> tuple[str, str, str]:
    e = html.escape
    n_new = sum(a["new"] for a in r["alerts"])
    subject = (f"Portfolio {r['date']}: {len(r['changes'])} momentum change{'s' if len(r['changes']) != 1 else ''}, "
               f"{n_new} new alert{'s' if n_new != 1 else ''}")
    spy = r["spy"]
    TD = "padding:7px 8px;border-bottom:1px solid #eaecef;font-size:13px"
    TH = f"padding:6px 8px;text-align:left;font-size:12px;color:{GREY};border-bottom:2px solid #d0d7de"
    H = [f"<div style='font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:720px;color:{INK}'>"]
    # header
    H.append(f"<div style='padding:14px 16px;background:#f6f8fa;border-radius:8px'>"
             f"<div style='font-size:18px;font-weight:700'>Portfolio check · {e(r['date'])}</div>"
             + "".join(f"<div style='color:{GREY};font-size:13px;margin-top:4px'><b style='color:{INK}'>{name}</b> "
                       f"{m['close']:,.2f} &nbsp;{_pct(m['change'] / 100, 1)} today · {_pct(m['p6m'] / 100)} over 6 months</div>"
                       for name, m in (("SPY", spy), ("QQQ", r.get("qqq"))) if m)
             + "</div>")

    # 1) momentum: what changed today
    H.append("<h3 style='margin:20px 0 8px'>Momentum: what changed today</h3>")
    if r["changes"]:
        H.append("<table style='border-collapse:collapse;width:100%'>")
        for c in sorted(r["changes"], key=lambda c: (not c["up"], c["symbol"])):
            arrow, col = ("▲", GREEN) if c["up"] else ("▼", RED)
            body = (f"{e(c['from'])} → <b>{e(c['to'])}</b>" if c["kind"] == "rating" else e(c["text"]))
            H.append(f"<tr><td style='{TD};width:20px;color:{col}'>{arrow}</td><td style='{TD};width:70px'>"
                     f"<b>{e(c['symbol'])}</b></td><td style='{TD}'>{body}</td>"
                     f"<td style='{TD};text-align:right'>{_pct(c['change'] / 100, 1)}</td></tr>")
        H.append("</table>")
    else:
        H.append(f"<p style='color:{GREY};margin:4px 0'>No momentum changes today.</p>")
    up = ", ".join(r["strong_up"]) or "none"
    dn = ", ".join(r["strong_down"]) or "none"
    up_pill = _pill(f"Strong up · {len(r['strong_up'])}", "#dafbe1", GREEN)
    dn_pill = _pill(f"Strong down · {len(r['strong_down'])}", "#ffebe9", RED)
    H.append(f"<p style='font-size:13px;margin:10px 0 0'>{up_pill} <span style='color:{GREY}'>{e(up)}</span></p>"
             f"<p style='font-size:13px;margin:6px 0 0'>{dn_pill} <span style='color:{GREY}'>{e(dn)}</span></p>")
    if r["big_week"]:
        wk_pill = _pill(f"Big moves this week · {len(r['big_week'])}", "#fff8c5", AMBER)
        H.append(f"<p style='font-size:13px;margin:6px 0 0'>{wk_pill} <span style='color:{GREY}'>"
                 f"{e(', '.join(r['big_week']))}</span></p>")

    # 2) alerts that need action
    new_alerts = [a for a in r["alerts"] if a["new"]]
    H.append("<h3 style='margin:22px 0 8px'>Needs a look</h3>")
    if new_alerts:
        for a in new_alerts:
            H.append(f"<div style='border-left:4px solid {RED};background:#fff8f7;padding:8px 12px;margin:6px 0;"
                     f"border-radius:4px'><b>{e(a['symbol'])}</b> <span style='color:{GREY};font-size:13px'>"
                     f"{e(CLS_LABEL.get(a['cls'], (a['cls'], ''))[0])} · {a['change']:+.1f}% today</span><br>"
                     + "<br>".join(f"<span style='font-size:13px'>{e(w)}</span>" for w in a["why"]) + "</div>")
    else:
        H.append(f"<div style='border-left:4px solid {GREEN};background:#f6fff8;padding:8px 12px;border-radius:4px;"
                 f"font-size:13px'>Nothing new needs action today.</div>")

    # 3) where the money is
    al = r["allocation"]
    H.append(f"<h3 style='margin:22px 0 4px'>Where your money is</h3><div style='color:{GREY};font-size:12px;"
             f"margin-bottom:8px'>${al['total']:,.0f} in stocks and ETFs (cash and options not included)</div>")
    for t in al["themes"]:
        H.append(f"<div style='font-size:13px;margin:2px 0 10px'>{_pill(t['name'] + ' theme', '#ddf4ff', '#0969da')} "
                 f"<b>{t['pct'] * 100:.0f}%</b> of your money <span style='color:{GREY}'>(holdings on your "
                 f"\"{e(t['source'])}\" watchlist: {e(', '.join(t['symbols']) or 'none')})</span></div>")
    for c in al["concentrated"]:
        H.append(f"<div style='font-size:13px;margin:2px 0 10px'>{_pill('Concentration', '#fff8c5', AMBER)} "
                 f"<b>{e(c['symbol'])}</b> alone is <b>{c['pct'] * 100:.0f}%</b> of your money "
                 f"<span style='color:{GREY}'>(above your {al['concentration_limit'] * 100:.0f}% single-stock limit)</span></div>")
    H.append("<table style='border-collapse:collapse;width:100%'>")
    for sct in al["sectors"]:
        w = max(1, round(sct["pct"] * 100))
        H.append(f"<tr><td style='padding:4px 8px 4px 0;font-size:13px;width:150px;white-space:nowrap'>{e(sct['name'])}</td>"
                 f"<td style='padding:4px 0;width:45%'><div style='background:#0969da;opacity:.85;height:12px;"
                 f"border-radius:3px;width:{w}%'></div></td>"
                 f"<td style='padding:4px 8px;font-size:13px;text-align:right;width:44px'><b>{sct['pct'] * 100:.0f}%</b></td>"
                 f"<td style='padding:4px 0;font-size:12px;color:{GREY}'>{e(', '.join(sct['symbols']))}</td></tr>")
    H.append("</table>")

    # 4) positions table
    H.append(f"<h3 style='margin:22px 0 4px'>Your positions ({len(r['positions'])})</h3>"
             f"<div style='color:{GREY};font-size:12px;margin-bottom:6px'>Sorted: alerts, then momentum (weakest first), then biggest fall from the 3-month high.</div>")
    H.append("<table style='border-collapse:collapse;width:100%'><tr>"
             f"<th style='{TH}'>Stock</th><th style='{TH}'>Type</th><th style='{TH};text-align:right'>Today</th>"
             f"<th style='{TH};text-align:right'>vs cost</th><th style='{TH};text-align:right'>vs 3-mo high</th>"
             f"<th style='{TH}'>Momentum</th></tr>")
    for p in r["positions"]:
        lab, col = CLS_LABEL.get(p["cls"], (p["cls"], GREY))
        bg, fg = MOM_COLOR.get(p["momentum"], ("#f3f4f6", GREY))
        flag = f" <span style='color:{RED}'>●</span>" if p["why"] else ""
        H.append(f"<tr><td style='{TD}'><b>{e(p['symbol'])}</b>{flag}</td>"
                 f"<td style='{TD};color:{col};font-size:12px'>{e(lab)}</td>"
                 f"<td style='{TD};text-align:right'>{_pct(p['change'] / 100, 1)}</td>"
                 f"<td style='{TD};text-align:right'>{_pct(p['vs_cost'])}</td>"
                 f"<td style='{TD};text-align:right'>{_pct(p['off_3m_high'])}</td>"
                 f"<td style='{TD}'>{_pill(p['momentum'], bg, fg)}</td></tr>")
    H.append("</table>")

    # 5) new ideas outside your lists: compact, at the end
    def idea_block(title, note, items, metric):
        SM = "padding:4px 6px;border-bottom:1px solid #f0f1f3;font-size:12px"
        H.append(f"<div style='margin-top:14px;font-size:13px;font-weight:600'>{e(title)} "
                 f"<span style='color:{GREY};font-weight:400;font-size:11px'>· {e(note)}</span></div>"
                 "<table style='border-collapse:collapse;width:100%;margin-top:4px'>")
        for i in items:
            H.append(f"<tr><td style='{SM};width:60px'><b>{e(i['symbol'])}</b></td>"
                     f"<td style='{SM};color:{GREY}'>{e(i['name'][:26])} · {e(i['industry'])} · ${i['cap_b']:,.0f}B</td>"
                     f"<td style='{SM};text-align:right;white-space:nowrap'>{metric(i)}</td></tr>")
        H.append("</table>")
    if r.get("ideas") or r.get("early_ideas"):
        H.append(f"<div style='margin-top:22px;font-size:11px;color:{GREY}'>New ideas · whole US market, $2B+, "
                 "not on your watchlists or in your portfolio · not advice</div>")
    if r.get("ideas"):
        idea_block("Steady uptrends", "rising for 6+ months", r["ideas"],
                   lambda i: f"{_pct(i['p6m'] / 100)} <span style='color:{GREY}'>6m</span>")
    if r.get("early_ideas"):
        idea_block("Early movers", "strong last month, still rising this week; reverse more often",
                   r["early_ideas"], lambda i: f"{_pct(i['p1m'] / 100)} <span style='color:{GREY}'>1m</span> · "
                                               f"{_pct(i['p1w'] / 100)} <span style='color:{GREY}'>1w</span>")
    if r.get("ideas_dropped"):
        H.append(f"<div style='color:{GREY};font-size:10px;margin-top:3px'>Left out after a news check: "
                 f"{e('; '.join(r['ideas_dropped']))}</div>")
    H.append(f"<p style='color:#8c959f;font-size:11px;margin-top:18px'>{r['watchlist_count']} watchlist symbols checked. "
             "Speculative: alert 5% below the highest close since tracking began. Blue chips: only serious news or an "
             "8%+ drop. Rules: config/settings.yaml. Prompts to look, not buy or sell advice.</p></div>")

    # plain-text version
    qqq = r.get("qqq")
    T = [f"Portfolio check {r['date']} | SPY {spy['close']:,.2f} ({spy['change']:+.1f}% today, {spy['p6m']:+.0f}% 6m)"
         + (f" | QQQ {qqq['close']:,.2f} ({qqq['change']:+.1f}% today, {qqq['p6m']:+.0f}% 6m)" if qqq else ""), "",
         "MOMENTUM: WHAT CHANGED TODAY"]
    T += [f"- {_change_text(c)}" for c in r["changes"]] or ["No momentum changes today."]
    T += [f"Strong up ({len(r['strong_up'])}): {up}", f"Strong down ({len(r['strong_down'])}): {dn}"]
    if r["big_week"]:
        T.append(f"Big moves this week ({len(r['big_week'])}): {', '.join(r['big_week'])}")
    T += ["", "NEEDS A LOOK"]
    T += [f"- {a['symbol']} ({a['change']:+.1f}% today): " + "; ".join(a["why"]) for a in new_alerts] or ["Nothing new."]
    al = r["allocation"]
    T += ["", f"WHERE YOUR MONEY IS (${al['total']:,.0f} in stocks and ETFs)"]
    T += [f"{t['name']} theme: {t['pct'] * 100:.0f}% ({', '.join(t['symbols'])})" for t in al["themes"]]
    T += [f"Concentration: {c['symbol']} alone is {c['pct'] * 100:.0f}% (limit {al['concentration_limit'] * 100:.0f}%)"
          for c in al["concentrated"]]
    T += [f"{x['name']:18}{x['pct'] * 100:5.0f}%  {', '.join(x['symbols'])}" for x in al["sectors"]]
    T += ["", "YOUR POSITIONS (alerts, then weakest momentum, then biggest fall from 3-month high)", f"{'Stock':7}{'Type':11}{'Today':>8}{'vs cost':>9}{'vs 3m hi':>10}  Momentum"]
    fmt = lambda x, d=0: "–" if x is None else f"{x * 100:+.{d}f}%"
    for p in r["positions"]:
        T.append(f"{p['symbol'] + (' *' if p['why'] else ''):7}{CLS_LABEL.get(p['cls'], (p['cls'],))[0]:11}"
                 f"{fmt(p['change'] / 100, 1):>8}{fmt(p['vs_cost']):>9}{fmt(p['off_3m_high']):>10}  {p['momentum']}")
    if r.get("ideas"):
        T += ["", "NEW IDEAS: STEADY UPTRENDS (whole US market, $2B+, not on your lists)"]
        T += [f"- {i['symbol']} ({i['industry']}, ${i['cap_b']:,.1f}B): {i['why']}" for i in r["ideas"]]
    if r.get("early_ideas"):
        T += ["", "NEW IDEAS: EARLY MOVERS (last month; reverse more often)"]
        T += [f"- {i['symbol']} ({i['industry']}, ${i['cap_b']:,.1f}B): {i['why']}" for i in r["early_ideas"]]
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
