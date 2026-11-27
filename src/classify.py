"""Blue chip vs speculative, with the reasons.

Blue chip only if every rule in settings.classification.blue_chip passes.
Anything else is speculative, and every failed rule is listed as a reason,
e.g. "ANT: not profitable (EPS -16.28); listed under 5 years (IPO 2026-11-19)".
Data: Finnhub /stock/profile2 + /stock/metric (free), S&P 500 list from TradingView.
"""
from __future__ import annotations
from datetime import date

FINANCIAL_INDUSTRIES = {"Banking", "Insurance", "Financial Services"}


def classify(symbol: str, profile: dict, metric: dict, in_sp500: bool,
             rules: dict, today: date | None = None) -> tuple[str, list[str]]:
    """Return (class, reasons). A check whose data is missing is SKIPPED and
    reported as "missing data: ..." - it never counts as a failure, so a
    profitable company can't become speculative because a field is absent."""
    today = today or date.today()
    failed, missing = [], []
    us = (profile.get("country") or "US") == "US"
    if rules.get("sp500_member") and us and not in_sp500:
        failed.append("not in the S&P 500")   # foreign firms can't join; cap rule still applies

    cap = profile.get("marketCapitalization")
    if cap is None:
        missing.append("market cap")
    elif cap / 1000 < rules["min_market_cap_usd_b"]:          # Finnhub reports millions
        failed.append(f"market cap ${cap / 1000:.0f}B < ${rules['min_market_cap_usd_b']}B")

    if rules.get("profitable_ttm"):
        eps, margin = metric.get("epsTTM"), metric.get("netProfitMarginTTM")
        known = [v for v in (eps, margin) if v is not None]
        if not known:
            missing.append("EPS and net margin")
        elif any(v <= 0 for v in known):
            failed.append(f"not profitable (EPS {eps}, net margin {margin})")

    pe = metric.get("peTTM")
    if pe is not None and pe > rules["max_pe"]:
        failed.append(f"very high P/E ({pe:.0f})")

    if profile.get("finnhubIndustry") not in FINANCIAL_INDUSTRIES:
        de = metric.get("totalDebt/totalEquityQuarterly")
        if de is None:
            missing.append("debt/equity")
        elif de > rules["max_debt_to_equity"]:
            failed.append(f"high debt (debt/equity {de:.1f})")

    ipo = profile.get("ipo")
    if not ipo:
        missing.append("IPO date")
    else:
        years = (today - date.fromisoformat(ipo)).days / 365.25
        if years < rules["min_years_listed"]:
            failed.append(f"listed under {rules['min_years_listed']} years (IPO {ipo})")

    reasons = failed + ([f"missing data: {', '.join(missing)}"] if missing else [])
    return ("speculative" if failed else "blue_chip"), reasons

LEVERAGE_WORDS = ("2X", "3X", "-1X", "-2X", "LEVERAGE", "ULTRA", "INVERSE", "BULL", "BEAR")


def classify_holding(symbol: str, description: str, profile: dict, metric: dict,
                     in_sp500: bool, rules: dict, overrides: dict | None = None,
                     today: date | None = None) -> tuple[str, list[str]]:
    """Wrapper used by the daily run: handles overrides and ETFs first."""
    if overrides and symbol in overrides:
        return overrides[symbol], ["set by you in config/local.yaml"]
    if not profile:                                   # no company profile -> ETF/fund
        d = (description or "").upper()
        if any(w in d for w in LEVERAGE_WORDS):
            return "speculative", ["leveraged/inverse ETF (loses value in choppy markets)"]
        return "fund", ["ETF or fund (no company fundamentals)"]
    return classify(symbol, profile, metric, in_sp500, rules, today)
