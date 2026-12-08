# Daily run — agent runbook

Written for any agent (Claude today, a smaller model such as Nemotron later).
The agent only **collects data and sends the email**. Every rating and alert is
decided by the Python scripts. Save tool results **exactly as returned** — never
retype numbers.

Inputs you need: TradingView MCP, Google Drive, Gmail, a shell with Python 3.10+.

## 0. Setup
```bash
git clone https://github.com/siddharthj/ai-portfolio-tracker-and-screener.git && cd ai-portfolio-tracker-and-screener
pip install -r requirements.txt
mkdir -p data/run data/holdings
```

## 1. Files from Google Drive (folder in `config/local.yaml` → `google_drive_folder`, default "Stock Positions")
- Download the **newest** CSV/XLSX in that folder into `data/holdings/`.
- Download `screener.env` and save it as `.env`. Never print its contents.
- If `local.yaml` is in the folder, save it as `config/local.yaml`.

## 2. Is the market open today?
Get `AMEX:SPY` with columns `close, change`. If US markets are closed today
(weekend or exchange holiday), stop: send nothing.

## 3. Watchlists
Call `list_watchlists`; save the result as `data/run/watchlists.json`.

## 4. Holdings → TradingView symbols
```bash
python3 src/holdings.py        # stock holdings + underlyings of option positions
```
First map each ticker using the watchlists you already saved (an entry such as
`NASDAQ:NVDA` gives `NVDA -> NASDAQ:NVDA`). Only for tickers not found there,
call `search_symbols` (type stock or etf; NASDAQ / NYSE / AMEX / CBOE).
Save `{"TICKER": "EXCHANGE:TICKER"}` as `data/run/symbol_map.json`.

## 5. Classification (Finnhub, plain HTTP)
```bash
set -a; . ./.env; set +a
python3 src/fetch_fundamentals.py TICKER="DESCRIPTION FROM BROKER FILE" ...
```
This also writes `data/run/industries.json` (used for the sector breakdown).
(Optional: save the S&P 500 list, one ticker per space, as `data/run/sp500.txt`
from `run_screener` with `{"index": "S&P 500"}`; without it US stocks fail the
S&P rule.)

Earnings dates for the "Coming up" section (Finnhub, no TradingView calls):
```bash
python3 src/fetch_earnings.py $(python3 src/holdings.py)     # -> data/run/earnings.json
```

## 6. Quotes
`get_symbol_data_batch` (max 50 symbols per call) for: every watchlist symbol,
every `symbol_map` value, `AMEX:SPY` and `NASDAQ:QQQ`, with columns
`close, change, Perf.W, SMA50, SMA200, Perf.1M, Perf.6M, price_52_week_high, High.3M, Low.3M, High.All, type`.
(`High.All` = all-time high, shown as "From ATH"; `type` keeps funds, futures and crypto out of the
watchlist section. Neither costs extra calls.)
Save each result as `data/run/quotes_<n>.json`. Save only the JSON: if the tool appends a
quota note after it, leave the note out.

## 7. Price history for holdings (one call each: trailing stop + streak)
For **every** holding: `get_ohlcv` with `format = columns` and
`date_from = positions.speculative.tracking_start` — or `count = 12` if that gives
fewer than 12 bars. Save as `data/run/ohlcv_<TICKER>.json`.

## 7b. Streak check for other watchlist symbols
Only for watchlist symbols that are not holdings and whose `Perf.W` is at least
`momentum.streak_prefilter_week_pct` up or down: `get_ohlcv` with `count = 12`,
`format = columns`. Save as `data/run/bars_<EXCHANGE>_<TICKER>.json`.

## 7c. One year of weekly bars (for "Off bottom")
For every holding **and** `AMEX:SPY` and `NASDAQ:QQQ`: `get_ohlcv` with `interval = 1W`, `count = 53`,
`format = columns`. Save as `data/run/weekly_<TICKER>.json` (e.g. `weekly_SPY.json`). Without these files
the email still works and shows "—" under "Off bottom".

Tool-call budget: TradingView limits calls per minute and per day.
- **Make TradingView calls one after another, never several at once.** A burst of parallel calls trips a
  10-minute cooldown. If a cooldown starts, wait it out and continue.
- A typical run is about 1 + 5 + holdings (step 7) + holdings + 2 (step 7c) + blue-chip news calls.
- If the daily quota runs short, skip in this order: step 7b, then step 8b, then step 7c.

## 8. Blue-chip news (the only judgement step)
For each `blue_chip` holding (and any holding down 8%+ today), `get_news` (limit 10).
Flag a headline **only** if it clearly reports one of
`positions.blue_chip.bad_news_categories` in `config/settings.yaml`.
Do not flag analyst opinions, price targets, or "stock falls" headlines.
A headline that only announces a **future date** (a ruling, hearing or vote) is not a flag:
save it to `data/run/events.json` as `[{"symbol", "date": "YYYY-MM-DD", "title", "link"}]` so it shows
under "Coming up". Example: "UK CMA to make final decision on Microsoft ... by Feb 13".
Save `{"TICKER": [{"category": ..., "title": ..., "link": ...}]}` as
`data/run/news_flags.json` (use `{}` when nothing qualifies).

## 8b. New ideas (whole market, skip if `report.market_wide_screener` is false)
1. `run_screener` with filters `{"close": [5, null], "Perf.Y": [0, null], "Perf.6M": [0, null]}`,
   `symbol_types ["stock"]`, `sort_by "AvgValue.Traded_10d"`, `sort_order "desc"`, `limit 700`, columns
   `name, close, AvgValue.Traded_10d, Perf.1M, Perf.3M, Perf.6M, Perf.Y, SMA50, SMA200,
   price_52_week_high, beta_1_year, Volatility.M`. Save the result as `data/run/screen_1.json`.
   Then a second `run_screener` for early movers: filters `{"close": [5, null], "Perf.1M": [15, null], "Perf.W": [0, null]}`,
   same sort/limit, columns `name, close, AvgValue.Traded_10d, Perf.W, Perf.1M, SMA50, price_52_week_high,
   beta_1_year, Volatility.M`. Save as `data/run/early_1.json`.
2. `set -a; . ./.env; set +a; python3 src/build_input.py && python3 src/ideas.py`
   (ranks the screen, checks market cap and industry on Finnhub → `data/run/ideas.json`).
3. For each steady idea and early mover, `get_news` (limit 5). If a headline reports a **pending
   acquisition, merger or buyout**, add it to `data/run/idea_flags.json` as
   `{"TICKER": "pending acquisition: <headline>"}`. Nothing else is a reason to drop an idea.

## 9. Build and send
```bash
set -a; . ./.env; set +a
python3 src/build_input.py
python3 src/report.py          # prints the subject
```
Run both commands after loading `.env` (`set -a; . ./.env; set +a`).
Send **one** Gmail `send_message` with `to` = `reports/summary.json` → `to`
(from `REPORT_EMAILS` in `.env`), subject = `subject`,
`htmlBody` = `reports/email.html`, `body` = `reports/email.txt`.
If `to` is empty, do not send.

## Never
- commit or upload anything from `data/`, `reports/`, `.env`, `config/local.yaml`
- change a rating, invent an alert, or add advice to the email
