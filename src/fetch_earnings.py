"""Upcoming earnings dates for holdings (Finnhub, plain HTTP; no TradingView quota).

Usage: python3 src/fetch_earnings.py TICKER ...   -> data/run/earnings.json
Writes [{"symbol", "date", "hour"}] for the next report.coming_up_days days.
hour: "bmo" before open, "amc" after close, "" unknown.
"""
from __future__ import annotations
import datetime as dt, json, os, sys, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import config


def main(tickers: list[str]) -> None:
    s = config.load()
    days = s["report"].get("coming_up_days", 30)
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        raise SystemExit("FINNHUB_API_KEY not set (load .env first)")
    start = dt.date.today()
    url = (f"https://finnhub.io/api/v1/calendar/earnings?from={start}&to={start + dt.timedelta(days=days)}"
           f"&token={key}")
    rows = json.load(urllib.request.urlopen(url, timeout=30)).get("earningsCalendar", [])
    want = set(tickers)
    out = sorted(({"symbol": r["symbol"], "date": r["date"], "hour": r.get("hour") or ""}
                  for r in rows if r.get("symbol") in want), key=lambda r: r["date"])
    Path("data/run").mkdir(parents=True, exist_ok=True)
    json.dump(out, open("data/run/earnings.json", "w"), indent=1)
    print(f"earnings.json: {len(out)} upcoming reports for {len(want)} tickers")


if __name__ == "__main__":
    main(sys.argv[1:])
