import glob, yaml, pandas as pd
from backtest_exits import load, simulate, buy_hold, period_cagr, EVAL_START

s = yaml.safe_load(open("config/settings.yaml"))
cost = s["backtest"]["cost_bps_round_trip"]
variants = [("atr", k) for k in (2.5, 3.0, 3.5, 4.0)] + [("pct", p) for p in (0.15, 0.20, 0.25)]
rows = []
for f in sorted(glob.glob("data/cache/prices/*.csv")):
    sym = f.split("/")[-1][:-4].split("_", 1)[1]
    df = load(f)
    bh = buy_hold(df, cost)
    if not bh:
        print(f"skipping {sym}: under 50 trading days since {EVAL_START}"); continue
    rows.append(dict(sym=sym, rule="buy&hold", **{k: v for k, v in bh.items() if k != "equity"},
                     cagr_2011_19=period_cagr(bh["equity"], "2011-01-01", "2019-12-31"),
                     cagr_2020_26=period_cagr(bh["equity"], "2020-01-01", "2026-12-31")))
    for kind, p in variants:
        r = simulate(df, kind, p, cost)
        if not r: continue
        name = f"ATR x{p}" if kind == "atr" else f"trail {int(p*100)}%"
        rows.append(dict(sym=sym, rule=name, **{k: v for k, v in r.items() if k != "equity"},
                         cagr_2011_19=period_cagr(r["equity"], "2011-01-01", "2019-12-31"),
                         cagr_2020_26=period_cagr(r["equity"], "2020-01-01", "2026-12-31")))
res = pd.DataFrame(rows)
res.to_csv("reports/exit_test_results.csv", index=False)
pd.set_option("display.width", 200)
fmt = res.copy()
for c in ["cagr", "max_dd", "exposure", "worst_trade", "cagr_2011_19", "cagr_2020_26"]:
    fmt[c] = (fmt[c] * 100).round(1)
fmt["multiple"] = fmt["multiple"].round(1)
print(fmt.to_string(index=False))
print("\n=== Average across stocks (excl. SPY) ===")
agg = res[res.sym != "SPY"].groupby("rule")[["cagr", "max_dd", "exposure", "worst_trade", "cagr_2011_19", "cagr_2020_26"]].mean()
print((agg * 100).round(1).sort_values("max_dd", ascending=False).to_string())
