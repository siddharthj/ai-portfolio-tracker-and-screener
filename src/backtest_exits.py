"""Per-stock test of the sell rule: trailing stop vs buy-and-hold.

Rules (fixed before looking at results):
  * Signals use the day's close; trades execute at the NEXT day's open (no look-ahead).
  * Entry : close > SMA200 and SMA50 > SMA200. After a stop-out, re-entry also
            needs a new 50-day closing high (stops instant re-buying).
  * Exit  : close < highest close since entry - k x ATR(14)      (ATR variant)
            close < highest close since entry x (1 - p)         (percent variant)
  * Costs : cost_bps_round_trip / 2 per side.
  * Period: evaluation starts 2011-01-03 (2010 used to warm up the averages).
  * Buy-and-hold buys at the first open of the evaluation period.
Caveat: prices are split-adjusted only (no dividends), which slightly
understates buy-and-hold for dividend payers.
"""
from __future__ import annotations
import numpy as np
import pandas as pd

EVAL_START = "2011-01-03"


def load(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["date"]).set_index("date")
    df["sma50"] = df.close.rolling(50).mean()
    df["sma200"] = df.close.rolling(200).mean()
    tr = pd.concat([df.high - df.low, (df.high - df.close.shift()).abs(),
                    (df.low - df.close.shift()).abs()], axis=1).max(axis=1)
    df["atr14"] = tr.ewm(alpha=1 / 14, adjust=False).mean()      # Wilder ATR
    df["hi50"] = df.close.rolling(50).max()
    return df


def simulate(df: pd.DataFrame, kind: str, param: float, cost_bps_rt: float) -> dict:
    side_cost = cost_bps_rt / 2 / 1e4
    d = df[df.index >= EVAL_START]
    if len(d) < 50:
        return {}
    o, c = d.open.values, d.close.values
    gate = ((d.close > d.sma200) & (d.sma50 > d.sma200)).values
    newhigh = (d.close >= d.hi50).values
    atr = d.atr14.values

    equity = np.empty(len(d)); cash, shares = 1.0, 0.0
    in_pos, stopped_once, peak, entry_px = False, False, 0.0, 0.0
    pending = None; trades = []; days_in = 0
    for i in range(len(d)):
        if pending == "buy":
            shares = cash * (1 - side_cost) / o[i]; cash = 0.0
            in_pos, peak, entry_px = True, c[i], o[i]
        elif pending == "sell":
            cash = shares * o[i] * (1 - side_cost); trades.append(o[i] / entry_px - 1)
            shares, in_pos, stopped_once = 0.0, False, True
        pending = None
        if in_pos:
            days_in += 1
            peak = max(peak, c[i])
            stop = peak - param * atr[i] if kind == "atr" else peak * (1 - param)
            if c[i] < stop:
                pending = "sell"
        else:
            if gate[i] and (not stopped_once or newhigh[i]):
                pending = "buy"
        equity[i] = cash + shares * c[i]
    if in_pos:
        trades.append(c[-1] / entry_px - 1)
    return _stats(pd.Series(equity, index=d.index), trades, days_in / len(d))


def buy_hold(df: pd.DataFrame, cost_bps_rt: float) -> dict:
    d = df[df.index >= EVAL_START]
    if len(d) < 50:
        return {}
    eq = d.close / d.open.iloc[0] * (1 - cost_bps_rt / 2 / 1e4)
    return _stats(eq, [eq.iloc[-1] - 1], 1.0)


def _stats(eq: pd.Series, trades: list, exposure: float) -> dict:
    yrs = (eq.index[-1] - eq.index[0]).days / 365.25
    dd = (eq / eq.cummax() - 1).min()
    return {"cagr": eq.iloc[-1] ** (1 / yrs) - 1, "max_dd": dd, "multiple": eq.iloc[-1],
            "exposure": exposure, "trades": len(trades),
            "worst_trade": min(trades) if trades else np.nan, "equity": eq}


def period_cagr(eq: pd.Series, start: str, end: str) -> float:
    """CAGR over a window; NaN when the stock has fewer than 2 prices in it
    (e.g. listed after 2019 for the 2011-2019 window)."""
    e = eq[(eq.index >= start) & (eq.index <= end)]
    if len(e) < 2 or (e.index[-1] - e.index[0]).days < 1:
        return float("nan")
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    return (e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1
