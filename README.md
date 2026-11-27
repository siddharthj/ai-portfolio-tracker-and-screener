# AI Portfolio Tracker & Screener

**A daily stock monitor that tells a long-term investor, in plain language, which
stocks are moving strongly (up or down) and which of their holdings need attention
— before a slow decline turns into a large loss.**

It combines an AI agent (for fetching data and reading news) with plain,
deterministic Python rules (for every decision), so each alert is repeatable and
explains exactly which rule fired.

> **Not investment advice.** Signals are prompts to look at a position, never buy or sell orders.

---

## How it works

```mermaid
flowchart LR
    subgraph SRC["Data sources"]
        TV["TradingView<br/>(MCP connector)<br/>prices · watchlists · news"]
        FH["Finnhub API<br/>P/E · debt · profitability"]
        GD["Google Drive<br/>broker holdings export"]
    end

    FETCH["AI agent<br/>fetches the data"]

    subgraph RULES["Python rules — same input, same output"]
        M["Momentum rating<br/>Strong up → Strong down"]
        E["Early signal<br/>moves of ±10% / ±20%<br/>vs 3-month range"]
        C["Classifier<br/>blue chip · speculative · fund"]
        P["Position alerts<br/>5% trailing stop (speculative)<br/>bad news only (blue chip)"]
    end

    WRITE["AI agent<br/>adds relevant news,<br/>writes a short summary"]
    OUT["Daily email<br/>~12:00 PT, 1 h before close"]

    TV --> FETCH
    FH --> FETCH
    GD --> FETCH
    FETCH --> M
    FETCH --> E
    FETCH --> C
    C --> P
    M --> WRITE
    E --> WRITE
    P --> WRITE
    WRITE --> OUT
```

1. **Fetch.** An AI agent pulls prices and watchlists from TradingView, company
   fundamentals from Finnhub, and the latest holdings export from Google Drive.
2. **Decide (code, not AI).** Python rules rate every watchlist stock's momentum,
   flag fast moves early, sort each holding into blue chip / speculative / fund,
   and check the alert rules for each group.
3. **Explain.** The agent attaches news only to stocks that triggered something
   and writes a short email. It cannot change a rating or invent an alert.

### What the email answers

| Question | How it's decided |
|---|---|
| Is this stock moving strongly, up or down? | 5 checks (price vs 50/200-day averages, 6-month return vs SPY, distance from 52-week high) → score −5…+5 → *Strong up · Up · Neutral · Down · Strong down* |
| Did it just start moving? | Fast tag when price is 10% / 20% beyond its 3-month high or low; 7 up/down days in a row; ±10% in a week |
| Which holdings are risky? | *Speculative* if any of: not profitable, P/E > 50, debt/equity > 3, market cap < $50B, listed < 5 years, leveraged ETF. Every reason is listed |
| Where is my money? | Value by sector (Finnhub industry, grouped), your own themes (e.g. % in stocks on your "AI" watchlist), and any single stock above 15% of the total |
| When should I hear about a holding? | Speculative: closes 5% below its highest close. Blue chip: only serious bad news (guidance cut, CEO exit, fraud probe, dividend cut…) or a one-day drop of 8%+ |

### Example output (real data, 25 Nov 2026)

```
SNDK  Strong down  score -3; 6m -65% (SPY -5%); 1m -53%; -75% from 52w high
NVDA  Strong down  score -3; 6m -30% (SPY -5%); 1m -30%; -39% from 52w high
ANET  Neutral      score +0; 6m +4% (SPY -5%); 1m -6%; -25% from 52w high

ANT   speculative  not in the S&P 500; not profitable (EPS -16.28, net margin -342.7); high debt (debt/equity 17.3); listed under 5 years (IPO 2026-11-19)
NVDA  blue_chip
```

---

## Engineering highlights

- **AI where it helps, code where it must be exact.** The agent handles data
  access (MCP connectors) and reading news; every rating and alert is plain
  Python driven by [`config/settings.yaml`](config/settings.yaml), where each
  threshold has its reason written next to it.
- **Rules checked against real history.** The sell rule and the early-signal
  thresholds were tested on daily prices (2011–2026 and 2016–2026 respectively); the measured trade-offs (for
  example, how often a 10% drop was a false alarm) are recorded in the settings
  and in [docs/PLAN.md](docs/PLAN.md).
- **Labelled test cases, like a test set.** [`tests/`](tests) pins known answers
  (e.g. "SNDK at −75% from its high must rate *Strong down*"), so a rule change
  can't quietly break a case that was already right.
- **Missing data is reported, never guessed.** A field the data source doesn't
  return is shown as *missing*, not treated as a failed check.
- **Data-quality guards.** Excludes stocks pinned by a pending acquisition,
  skips implausible returns (e.g. reverse splits), parses messy broker exports
  (cash lines, footers, options) and lists every skipped row.
- **Private by design.** Holdings, keys and personal settings are git-ignored;
  the public repo contains no personal or market data.

## Status

| Part | State |
|---|---|
| Momentum rating + early signal | ✅ built, tested |
| Blue chip / speculative classifier | ✅ built, tested on live Finnhub data |
| Holdings loader (CSV / Excel, Fidelity tested) | ✅ built |
| Sell-rule backtest | ✅ built (`src/run_exit_test.py`) |
| Market-wide screener | ✅ built, switched off in settings |
| Daily email + scheduled run | 🚧 in progress |

**Tech:** Python (pandas, numpy) · TradingView MCP · Finnhub API · Google Drive · Claude agent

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
pip install -r requirements.txt

# 1. Secrets (git-ignored)
cp .env.example .env
#    then edit .env: add your Finnhub key, optional FMP key, and SEC contact

# 2. Personal settings (git-ignored)
cp config/local.example.yaml config/local.yaml
#    then edit: optional overrides (watchlists are read from TradingView automatically)
```

```bash
# 3. Your holdings (git-ignored)
#    Drop CSV or Excel files into data/holdings/ — broker exports are fine.
#    See data/holdings/README.md for the columns that are recognised.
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
| `universe.discovery.min_avg_dollar_volume` | $20M | Liquidity floor for stocks outside the indexes |
| `positions.alert_from_cost_pct` | −5, −10 | Alerts from your buy price |
| `positions.speculative.trailing_stop_pct` | 5 | Alert when a speculative holding closes this % below its highest close |
| `momentum.early_down_pcts` / `early_up_pcts` | 10, 20 | Fast-move tags vs the 3-month range |
| `report.market_wide_screener` | false | Also scan the whole market for new names |
| `fundamentals.filter.enabled` | false | Exclude e.g. unprofitable companies from ideas |
| `positions.holdings_dir` | `data/holdings` | Folder holding your positions files (git-ignored) |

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
src/                        momentum, classifier, holdings loader, screener, backtest
tests/                      labelled test cases
data/holdings/              your holdings files (git-ignored)
reports/                    generated reports (git-ignored)
```

## Contributing

Issues and pull requests are welcome. Please keep rule changes in
`settings.yaml` with a short reason, and include backtest results for any change
to the scoring.

## License

[MIT](LICENSE). Not investment advice; use at your own risk.
