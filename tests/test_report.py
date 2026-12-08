"""Alert rules in src/report.py, on small made-up data."""
import sys, yaml
import pandas as pd
sys.path.insert(0, "src")
from report import analyse

S = yaml.safe_load(open("config/settings.yaml"))

def q(close, change, **kw):
    base = dict(close=close, change=change, SMA50=close, SMA200=close, p1m=0, p6m=0,
                hi52=close, high_3m=close, low_3m=close)
    base.update(kw); return base

def run(quotes, hold_rows, cls, highs=None, news=None):
    inp = {"date": "2026-01-01", "spy": {"close": 100, "change": 0, "p6m": 0},
           "symbol_map": {k.split(":")[1]: k for k in quotes}, "quotes": quotes,
           "watchlists": {}, "spec_high_since_start": highs or {}, "news_flags": news or {}}
    return analyse(inp, pd.DataFrame(hold_rows), cls, S)

def test_cost_alert_only_on_crossing_day():
    # cost 100; yesterday 93 (-7%), today 88 (-12%) -> crossed -10% today
    r = run({"N:A": q(88, (88 / 93 - 1) * 100), "AMEX:SPY": q(100, 0)},
            [{"symbol": "A", "shares": 1, "cost_per_share": 100}], {"A": ["speculative", []]})
    assert len(r["alerts"]) == 1 and r["alerts"][0]["new"]
    # already below -10% yesterday -> no alert, only the under-water line
    r = run({"N:A": q(85, (85 / 88 - 1) * 100), "AMEX:SPY": q(100, 0)},
            [{"symbol": "A", "shares": 1, "cost_per_share": 100}], {"A": ["speculative", []]})
    assert r["alerts"] == [] and r["under_water"] == ["A -15%"]

def test_trailing_stop_5pct():
    r = run({"N:B": q(94, -1), "AMEX:SPY": q(100, 0)},
            [{"symbol": "B", "shares": 1, "cost_per_share": 50}], {"B": ["speculative", []]}, highs={"B": 100})
    assert any("trailing alert level" in w for w in r["alerts"][0]["why"])

def test_blue_chip_quiet_unless_big_drop_or_news():
    hold = [{"symbol": "C", "shares": 1, "cost_per_share": 500}]   # far below cost: still quiet
    r = run({"N:C": q(100, -3), "AMEX:SPY": q(100, 0)}, hold, {"C": ["blue_chip", []]})
    assert r["alerts"] == []
    r = run({"N:C": q(100, -9), "AMEX:SPY": q(100, 0)}, hold, {"C": ["blue_chip", []]})
    assert r["alerts"] and "down -9.0% today" in r["alerts"][0]["why"][0]
    r = run({"N:C": q(100, -1), "AMEX:SPY": q(100, 0)}, hold, {"C": ["blue_chip", []]},
            news={"C": [{"category": "dividend_cut", "title": "C cuts dividend", "link": ""}]})
    assert r["alerts"] and "dividend cut" in r["alerts"][0]["why"][0]

def test_streak_counting():
    from build_input import streak
    assert streak([1, 2, 3, 4, 5, 6, 7, 8]) == (7, 6)          # 7th higher close today -> new
    assert streak([5, 4, 3, 2, 1]) == (-4, -3)
    assert streak([1, 2, 3, 2]) == (-1, 2)                     # streak broken today
    assert streak([1, 2, 2, 3]) == (1, 0)                      # unchanged close breaks a streak

def test_streak_and_big_week_reported():
    S["momentum"]["streak_days"] = 7
    quotes = {"N:W": q(100, 1, p1w=12, streak=7, streak_prev=6), "N:X": q(100, 1, p1w=3, streak=8, streak_prev=7),
              "AMEX:SPY": q(100, 0)}
    inp = {"date": "d", "spy": {"close": 100, "change": 0, "p6m": 0}, "symbol_map": {}, "quotes": quotes,
           "watchlists": {"w": ["N:W", "N:X"]}, "spec_high_since_start": {}, "news_flags": {}}
    r = analyse(inp, pd.DataFrame(columns=["symbol", "shares", "cost_per_share"]), {}, S)
    streaks = [c for c in r["changes"] if c["kind"] == "streak"]
    assert [c["symbol"] for c in streaks] == ["W"]            # X reached 7 yesterday: not new
    assert r["big_week"] == ["W +12%"]


def test_allocation_sums_and_concentration():
    quotes = {"N:A": q(100, 0), "N:B": q(10, 0), "AMEX:SPY": q(100, 0)}
    inp = {"date": "d", "spy": {"close": 100, "change": 0, "p6m": 0}, "symbol_map": {"A": "N:A", "B": "N:B"},
           "quotes": quotes, "watchlists": {"AI list": ["N:A"]}, "spec_high_since_start": {}, "news_flags": {},
           "industries": {"A": "Semiconductors", "B": "Utilities"}}
    S2 = dict(S); S2["allocation"] = dict(S["allocation"], themes={"AI": "AI list"})
    hold = pd.DataFrame([{"symbol": "A", "shares": 8, "cost_per_share": 1}, {"symbol": "B", "shares": 20, "cost_per_share": 1}])
    al = analyse(inp, hold, {"A": ["blue_chip", []], "B": ["blue_chip", []]}, S2)["allocation"]
    assert al["total"] == 1000                                  # 8*100 + 20*10
    assert {x["name"]: round(x["pct"], 2) for x in al["sectors"]} == {"Semiconductors": 0.8, "Energy & power": 0.2}
    assert al["themes"][0]["pct"] == 0.8 and al["themes"][0]["symbols"] == ["A"]
    assert [c["symbol"] for c in al["concentrated"]] == ["A", "B"]   # both above the 15% limit


def test_early_movers_rank_steady_over_spike():
    from ideas import rank_early
    rows = pd.DataFrame([
        # steady climber: +25% month, low volatility, still rising
        {"symbol": "N:STEADY", "close": 50, "SMA50": 42, "price_52_week_high": 60, "AvgValue.Traded_10d": 5e7,
         "Perf.1M": 25, "Perf.W": 4, "Volatility.M": 2.0},
        # spike: +40% month but very volatile
        {"symbol": "N:SPIKE", "close": 50, "SMA50": 42, "price_52_week_high": 60, "AvgValue.Traded_10d": 5e7,
         "Perf.1M": 40, "Perf.W": 1, "Volatility.M": 12.0},
        # fading: up a lot this month but down this week -> excluded
        {"symbol": "N:FADE", "close": 50, "SMA50": 42, "price_52_week_high": 60, "AvgValue.Traded_10d": 5e7,
         "Perf.1M": 30, "Perf.W": -3, "Volatility.M": 2.0},
        # below its 50-day average -> excluded
        {"symbol": "N:WEAK", "close": 40, "SMA50": 42, "price_52_week_high": 60, "AvgValue.Traded_10d": 5e7,
         "Perf.1M": 20, "Perf.W": 2, "Volatility.M": 2.0},
    ])
    r = rank_early(rows, S)
    assert list(r["symbol"]) == ["N:STEADY", "N:SPIKE"], list(r["symbol"])


def test_parse_option_symbols():
    from holdings import parse_option
    assert parse_option(" -NVDA261218C160") == {"underlying": "NVDA", "expiry": "2026-12-18", "kind": "call", "strike": 160.0}
    assert parse_option("-UVXY261204P26")["kind"] == "put"
    assert parse_option("-SPY261127C740.5")["strike"] == 740.5
    assert parse_option("NVDA") is None and parse_option("SPAXX**") is None


def _redesign_inp(options=(), news=None, earnings=()):
    quotes = {"N:BIG": q(100, 0, ath=200), "N:LEV": q(10, 0, ath=1e9), "N:UV": q(18, 0), "AMEX:SPY": q(100, 0)}
    return {"date": "2026-12-02", "spy": {"close": 100, "change": 0, "p6m": 0},
            "symbol_map": {"BIG": "N:BIG", "LEV": "N:LEV", "UV": "N:UV"}, "quotes": quotes, "watchlists": {},
            "spec_high_since_start": {}, "news_flags": news or {}, "options": list(options),
            "earnings": list(earnings), "events": [], "positions_as_of": "2026-11-27"}


HOLD = pd.DataFrame([{"symbol": "BIG", "shares": 100, "cost_per_share": 50},
                     {"symbol": "LEV", "shares": 100, "cost_per_share": 10}])
CLS = {"BIG": ["blue_chip", []], "LEV": ["speculative", ["leveraged/inverse ETF"]]}


def test_option_expiring_in_the_money_is_a_decision():
    o = {"underlying": "UV", "expiry": "2026-12-04", "kind": "put", "strike": 26.0, "contracts": 5}
    r = analyse(_redesign_inp([o]), HOLD, CLS, S)
    d = [x for x in r["decide"] if x["kind"] == "option"]
    assert len(d) == 1 and round(d[0]["stake"]) == 4000            # (26 - 18) x 500
    assert "short 500 UV" in " ".join(d[0]["lines"])               # no shares held -> exercise makes a short
    assert r["positions_age_days"] == 5


def test_far_option_goes_to_coming_up_and_expired_is_noted():
    far = {"underlying": "BIG", "expiry": "2026-12-18", "kind": "call", "strike": 90.0, "contracts": -1}
    old = {"underlying": "BIG", "expiry": "2026-11-27", "kind": "call", "strike": 90.0, "contracts": 1}
    r = analyse(_redesign_inp([far, old]), HOLD, CLS, S)
    assert not [x for x in r["decide"] if x["kind"] == "option"]
    c = [x for x in r["coming_up"] if "expires" in x["title"]]
    assert c and "100 of your shares are sold at $90" in c[0]["detail"]   # covered call, in the money
    assert r["option_notes"] and "expired" in r["option_notes"][0]


def test_decisions_ranked_by_dollars_and_ath_hidden_for_leveraged():
    o = {"underlying": "UV", "expiry": "2026-12-04", "kind": "put", "strike": 26.0, "contracts": 5}
    news = {"BIG": [{"category": "guidance_cut", "title": "BIG cuts guidance", "link": ""}]}
    r = analyse(_redesign_inp([o], news), HOLD, CLS, S)
    assert [d["kind"] for d in r["decide"]] == ["news", "option"]   # $10,000 position before $4,000 option
    pos = {p["symbol"]: p for p in r["positions"]}
    assert pos["BIG"]["from_ath"] == -0.5 and pos["LEV"]["from_ath"] is None


def test_quiet_day_subject():
    from report import render
    r = analyse(_redesign_inp(), HOLD, CLS, S)
    subject, html_, text = render(r)
    assert "nothing to decide" in subject and "Nothing to decide today" in html_


def test_last_bottom_is_most_recent_unbroken_swing_low():
    from report import last_bottom
    t = list(range(10))
    lows = [10, 8, 9, 12, 11, 7, 9, 10, 9.5, 11]       # swing low 7 at week 5, never undercut after
    assert last_bottom(t, lows) == (7, 5)
    lows2 = [10, 8, 9, 12, 11, 7, 9, 10, 9.5, 6.5]     # a new low this week becomes the bottom
    assert last_bottom(t, lows2) == (6.5, 9)


def test_index_rows_and_off_bottom_in_market_view():
    inp = _redesign_inp()
    inp["quotes"]["AMEX:SPY"] = q(100, 0, ath=125)
    inp["weekly"] = {"SPY": {"t": [1, 2, 3, 4], "l": [90, 85, 80, 95]},
                     "BIG": {"t": [1, 2, 3, 4], "l": [120, 90, 80, 85]}}
    r = analyse(inp, HOLD, CLS, S)
    spy = r["indexes"][0]
    assert spy["symbol"] == "SPY" and round(spy["from_ath"], 6) == -0.2 and round(spy["from_bottom"], 6) == 0.25
    big = {p["symbol"]: p for p in r["positions"]}["BIG"]
    assert round(big["from_bottom"], 6) == 0.25 and big["low52"] == 80


def test_watchlist_always_fills_to_five_and_sections_in_order():
    from report import render
    inp = _redesign_inp()
    for i in range(7):
        inp["quotes"][f"N:W{i}"] = q(100 + i, 1, ath=200)
    inp["watchlists"] = {"wl": [f"N:W{i}" for i in range(7)]}
    r = analyse(inp, HOLD, CLS, S)
    assert len(r["watch_ups"]) == 5 and all(w["why"] for w in r["watch_ups"])
    _, html_, text = render(r)
    order = [html_.index(h) for h in ("Decide today", "Coming up", "Momentum list", "Watchlist: top", "Your positions")
             if h in html_]
    assert order == sorted(order)
    assert html_.index("SPY") < html_.index("Decide today")       # market header first, no money on top


if __name__ == "__main__":
    test_cost_alert_only_on_crossing_day(); test_trailing_stop_5pct()
    test_blue_chip_quiet_unless_big_drop_or_news(); test_streak_counting()
    test_streak_and_big_week_reported(); test_allocation_sums_and_concentration(); test_early_movers_rank_steady_over_spike(); print("report tests passed")
