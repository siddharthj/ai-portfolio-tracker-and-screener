"""Labelled examples: every rule change must still get these right.

Snapshot from TradingView, 2026-11-25 close. SPY 6-month return -5.19%.
Add a stock here whenever a rating looks wrong, then fix the rule.
"""
import sys
import pandas as pd
sys.path.insert(0, "src")
from momentum import rate

SPY_6M = -5.19
EXPECTED = {
    "SNDK": "Strong down",   # -75% from high: must never look healthy
    "NVDA": "Strong down",
    "MU": "Strong down",
    "IREN": "Strong down",
    "ANET": "Neutral",       # beating SPY but below its averages
    "SPCX": "New",           # under 200 days of history
}

# Only the few values the rule needs (kept inline so the public repo ships no data files).
ROWS = [{'symbol': 'SNDK', 'close': 73.61, 'SMA50': 161.47, 'SMA200': 160.84, 'p1m': -52.96, 'p6m': -64.99, 'py': 157.83, 'hi52': 294.3}, {'symbol': 'NVDA', 'close': 149.3, 'SMA50': 203.65, 'SMA200': 202.87, 'p1m': -29.94, 'p6m': -30.42, 'py': -14.64, 'hi52': 243.37}, {'symbol': 'MU', 'close': 601.25, 'SMA50': 895.48, 'SMA200': 776.48, 'p1m': -32.43, 'p6m': -37.17, 'py': 174.27, 'hi52': 1255.0}, {'symbol': 'IREN', 'close': 12.85, 'SMA50': 29.29, 'SMA200': 41.28, 'p1m': -46.52, 'p6m': -80.14, 'py': -72.67, 'hi52': 70.71}, {'symbol': 'ANET', 'close': 163.99, 'SMA50': 190.67, 'SMA200': 169.02, 'p1m': -5.87, 'p6m': 4.19, 'py': 33.98, 'hi52': 217.41}, {'symbol': 'SPCX', 'close': 127.44, 'SMA50': 146.59, 'SMA200': None, 'p1m': -13.21, 'p6m': -15.04, 'py': -15.04, 'hi52': 225.64}]

def test_expected():
    df = pd.DataFrame(ROWS).set_index("symbol")
    for sym, want in EXPECTED.items():
        got = rate(df.loc[sym], SPY_6M)[0]
        assert got == want, f"{sym}: expected {want}, got {got}"

def test_missing_6m_is_skipped_not_negative():
    row = pd.Series({"close": 100, "SMA50": 90, "SMA200": 80, "p6m": None, "p1m": 2, "hi52": 101})
    label, score, why = rate(row, SPY_6M)
    assert score == 4 and "missing: 6m return" in why, (score, why)

if __name__ == "__main__":
    test_missing_6m_is_skipped_not_negative()
    test_expected(); print("all", len(EXPECTED), "labelled examples pass")
