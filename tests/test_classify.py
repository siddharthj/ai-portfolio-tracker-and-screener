"""Values are Finnhub's free-plan data for 2026-11-26."""
import sys, yaml
from datetime import date
sys.path.insert(0, "src")
from classify import classify

RULES = yaml.safe_load(open("config/settings.yaml"))["classification"]["blue_chip"]
D = date(2026, 11, 26)
CASES = {  # symbol: (profile, metric, in_sp500, expected)
    "ANT":  ({"marketCapitalization": 1094454, "ipo": "2026-11-19", "finnhubIndustry": "Technology"},
             {"epsTTM": -16.28, "netProfitMarginTTM": -342.7, "peTTM": None, "totalDebt/totalEquityQuarterly": 17.3}, False, "speculative"),
    "NVDA": ({"marketCapitalization": 3598130, "ipo": "1999-01-22", "finnhubIndustry": "Semiconductors"},
             {"epsTTM": 9.31, "netProfitMarginTTM": 62.5, "peTTM": 15.9, "totalDebt/totalEquityQuarterly": 0.12}, True, "blue_chip"),
    "JPM":  ({"marketCapitalization": 841138, "ipo": "1969-03-05", "finnhubIndustry": "Banking"},
             {"epsTTM": 24.37, "netProfitMarginTTM": 33.3, "peTTM": 12.75, "totalDebt/totalEquityQuarterly": 3.32}, True, "blue_chip"),
    "CAT":  ({"marketCapitalization": 248789, "ipo": "1929-12-02", "finnhubIndustry": "Machinery"},
             {"epsTTM": 25.49, "netProfitMarginTTM": 15.2, "peTTM": 21.0, "totalDebt/totalEquityQuarterly": 2.1}, True, "blue_chip"),
    "RKLB": ({"marketCapitalization": 29718, "ipo": "2020-11-16", "finnhubIndustry": "Aerospace & Defense"},
             {"epsTTM": -0.37, "netProfitMarginTTM": -25.7, "peTTM": None, "totalDebt/totalEquityQuarterly": 0.0}, False, "speculative"),
}

def test_missing_data_is_not_a_failure():
    # $500B, EPS 5, but no net-margin / market-cap fields from the data source
    p = {"ipo": "1990-01-01", "finnhubIndustry": "Technology"}
    m = {"epsTTM": 5.0, "peTTM": 20, "totalDebt/totalEquityQuarterly": 0.5}
    got, why = classify("X", p, m, True, RULES, D)
    assert got == "blue_chip", why
    assert any("missing data" in w and "market cap" in w for w in why), why
    # a real loss still fails even if the other profit field is missing
    got, _ = classify("Y", p, {"epsTTM": -1.0}, True, RULES, D)
    assert got == "speculative"

def test_cases():
    for sym, (p, m, sp, want) in CASES.items():
        got, why = classify(sym, p, m, sp, RULES, D)
        print(f"{sym:5} {got:12} {'; '.join(why)}")
        assert got == want, sym

if __name__ == "__main__":
    test_cases(); test_missing_data_is_not_a_failure(); print("all passed")
