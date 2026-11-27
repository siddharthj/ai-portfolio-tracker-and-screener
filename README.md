# AI Portfolio Tracker & Screener

A daily stock screener and position tracker for long-term holders who want a
clear, rule-based answer to two questions:

1. **What's in a steady uptrend right now, and why?** (and what's weakest)
2. **Is any of my positions quietly losing value, even while my total is up?**

Every signal comes from plain, readable rules in `config/settings.yaml`, so the
same data always gives the same result and every alert names the rule that
fired. An AI agent only fetches data, reads news and writes the summary; it
never changes a score.

> **Status: work in progress.** The design and configuration are in place; the
> data layer, scoring engine, backtest and daily report are being built. See
> [docs/PLAN.md](docs/PLAN.md) for the roadmap.

> **Not investment advice.** This is a research tool. Signals are prompts to
> review a position, not buy or sell orders. Backtests are not a promise of
> future results.

---

## What it does

**Screener** (S&P 500 + Nasdaq 100 + liquid stocks outside the indexes + your watchlists)
- **Trend gate:** price above its 200-day average, 50-day above the 200-day
- **Score** (equal weights to start, tuned only by backtest):
  - *Return ÷ volatility* so low-beta steady gainers aren't drowned out by high-beta names
  - *Smoothness:* steady daily gains (research: these persist more than big jumps)
  - *Residual strength:* return beyond what the market (beta × SPY) and the sector explain
  - *Nearness to the 52-week high*
- **"Why is it moving?":** each move is split into market + sector + stock-specific
  parts, with news attached to the stock-specific part
- **Weakest list** for possible shorts, flagged with "check borrow and squeeze risk"

**Position tracker**
- Alerts at −5% / −10% from your cost
- Volatility-based (ATR) trailing stop from the highest close since you bought
- Lagging its sector ETF, closing below its 50-day average, or growing too large a share of the account
- Earnings coming up within 7 days

**Daily email** around noon US Pacific (one hour before the close): your positions,
top ideas, weakest names, one line on the market.

---

## Requirements

| What | Why | Cost |
|---|---|---|
| Python 3.10+ | Scoring engine and backtest | Free |
| An AI agent with the **TradingView MCP connector** (e.g. Claude) and a TradingView account | Prices, history, beta, volatility, news, index lists | TradingView plan required by the connector |
| [Finnhub](https://finnhub.io/register) API key | Earnings dates, company profile, industry | Free (personal use) |
| SEC EDGAR | Reported fundamentals, industry codes | Free, no key |
| [FMP](https://site.financialmodelingprep.com/register) API key | Cross-check for fundamentals | Optional; free plan covers a limited set of stocks |

The TradingView connector does **not** provide market cap, sector, P/E or
earnings, which is why Finnhub and SEC EDGAR are used for those.

---

## Setup

```bash
git clone https://github.com/siddharthj/ai-portfolio-tracker-and-screener.git
cd ai-portfolio-tracker-and-screener

# 1. Secrets (git-ignored)
cp .env.example .env
#    then edit .env: add your Finnhub key, optional FMP key, and SEC contact

# 2. Personal settings (git-ignored)
cp config/local.example.yaml config/local.yaml
#    then edit: your email and TradingView watchlist names
```

On macOS, files starting with `.` are hidden in Finder. Press **Cmd + Shift + .**
to show them, or run `open -e .env`.

**If your agent runs in a sandbox with a network allowlist** (e.g. Claude's cloud
environment), allow these domains: `finnhub.io`, `data.sec.gov`, `www.sec.gov`,
and optionally `financialmodelingprep.com`.

Run instructions will be added once the engine is built.

---

## Configuration

Everything tunable lives in [`config/settings.yaml`](config/settings.yaml), with
the reason for each default written next to it. Common changes:

| Setting | Default | Meaning |
|---|---|---|
| `report.max_long_ideas` / `max_short_ideas` | 10 / 10 | Ideas per email |
| `universe.discovery.min_avg_dollar_volume_30d` | $20M | Liquidity floor for stocks outside the indexes |
| `positions.alert_from_cost_pct` | −5, −10 | Alerts from your buy price |
| `positions.trailing_stop.atr_multiple` | 3.0 | Trailing-stop width (set by backtest) |
| `fundamentals.filter.enabled` | false | Exclude e.g. unprofitable companies from ideas |

Put personal overrides in `config/local.yaml` rather than editing `settings.yaml`.

---

## Privacy: what never gets committed

`.gitignore` excludes:
- `.env` and any other `.env.*` file (except `.env.example`)
- `config/local.yaml`
- `data/holdings/`, `data/cache/`, `reports/`
- all `.csv` / `.xlsx` files

Before your first push, check:

```bash
git check-ignore -v .env config/local.yaml   # both should be listed
git status --ignored                          # .env must not appear under "Changes to be committed"
```

Market data pulled from TradingView, Finnhub or FMP is subject to their terms;
it is cached locally and never committed.

---

## Research behind the rules

- George & Hwang (2004), *The 52-Week High and Momentum Investing*, Journal of Finance
- Da, Gurun & Warachka (2014), *Frog in the Pan: Continuous Information and Momentum*, Review of Financial Studies
- Jegadeesh & Titman (1993), returns on buying winners and selling losers (12-1 month momentum)
- Han, Zhou & Zhu, *Taming Momentum Crashes: A Simple Stop-Loss Strategy*
- Lesmond, Schill & Zhou (2004), *The Illusory Nature of Momentum Profits* (why the liquidity floor)

---

## Project layout

```
config/settings.yaml        all tunable settings, with reasons
config/local.example.yaml   template for your personal overrides
docs/PLAN.md                design, decisions and roadmap
src/                        engine (in progress)
data/holdings/              your holdings files (git-ignored)
reports/                    generated reports (git-ignored)
```

## Contributing

Issues and pull requests are welcome. Please keep rule changes in
`settings.yaml` with a short reason, and include backtest results for any change
to the scoring.

## License

[MIT](LICENSE). Not investment advice; use at your own risk.
