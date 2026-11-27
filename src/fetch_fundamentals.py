"""Fetch Finnhub profile + metrics for holdings and classify them.

Plain HTTP, no AI needed: runs the same on a laptop, in the cloud, or under
any agent. Needs FINNHUB_API_KEY in the environment (.env).
Usage: python src/fetch_fundamentals.py SYMBOL=DESCRIPTION ...  -> data/run/classification.json
"""
from __future__ import annotations
import json, os, sys, time, urllib.request
from pathlib import Path
import yaml
sys.path.insert(0, str(Path(__file__).parent))
from classify import classify_holding


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.load(r)


def main(pairs: list[str]) -> None:
    import config
    s = config.load()
    overrides = s["classification"].get("overrides") or {}
    rules = s["classification"]["blue_chip"]
    sp500 = set(Path("data/run/sp500.txt").read_text().split()) if Path("data/run/sp500.txt").exists() else set()
    key = os.environ["FINNHUB_API_KEY"]
    out, industries = {}, {}
    for pair in pairs:
        sym, _, desc = pair.partition("=")
        p = _get(f"https://finnhub.io/api/v1/stock/profile2?symbol={sym}&token={key}")
        m = _get(f"https://finnhub.io/api/v1/stock/metric?symbol={sym}&metric=all&token={key}").get("metric", {})
        out[sym] = classify_holding(sym, desc, p, m, sym in sp500, rules, overrides)
        industries[sym] = p.get("finnhubIndustry") or ""
        time.sleep(1.1)  # Finnhub free plan: 60 calls/minute
    Path("data/run").mkdir(parents=True, exist_ok=True)
    json.dump(out, open("data/run/classification.json", "w"), indent=1)
    json.dump(industries, open("data/run/industries.json", "w"), indent=1)
    print(f"classified {len(out)} holdings -> data/run/classification.json")


if __name__ == "__main__":
    main(sys.argv[1:])
