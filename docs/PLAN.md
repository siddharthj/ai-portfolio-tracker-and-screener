# Plan

Status: scope simplified on 2026-11-26 (see below).

## Current scope (what the daily email does)
1. **Watchlist momentum** — every watchlist stock rated High / Medium / Low
   from five current-state checks (`src/momentum.py`). No buy/sell advice.
2. **Positions** — each holding is blue chip or speculative (`src/classify.py`):
   - speculative: alert at 5% below the highest close since purchase
   - blue chip: silent unless serious bad news or a one-day drop of 8%+
Market-wide screener and short ideas are built but switched off in settings.

## Goal
1. Find stocks in steady uptrends (and the weakest, for shorts) every trading day.
2. Track each holding on its own so one losing position can't hide behind a rising total.
3. Give a clear, rule-based "time to review/sell" signal for a long-term holder.

## Build order
1. Data layer: TradingView OHLCV + screener snapshot, cached locally
2. Sector map (SEC industry codes -> sector/industry ETF) + peer baskets
3. Scoring engine (trend gate, 4-part score, why-split)
4. Backtest (design 2011-2019, judge 2020-2026) + Pine cross-check of the trailing stop
5. Report + daily scheduled run (11:45am PT, email by noon)
6. Holdings tracker (last; needs holdings files)

## Daily data flow (TradingView only)
1. **Stage 1** — one TradingView screener call over all US stocks (price >= $5,
   up over 6 and 12 months, sorted by liquidity). `src/stage1.py` applies the
   trend gate and ranks on return/volatility, nearness to 52-week high and
   return beyond beta x SPY. Output: a shortlist of ~40.
2. **Stage 2** — daily bars only for the shortlist + holdings: smoothness,
   sector-relative strength, ATR trailing stop.
3. Pinned stocks (near-zero volatility at a 52-week high) are excluded: these
   are almost always pending acquisitions (verified: DV, HZO on 2026-11-26).

## Key decisions and why
| Decision | Reason |
|---|---|
| Rank on return / volatility, not raw return | Raw return favours high-beta names; low-beta steady gainers get missed |
| Smoothness component | Steady, continuous gains show stronger continuation (Da, Gurun & Warachka 2014) |
| Residual (beyond beta*SPY and sector) | Separates the stock's own strength from the market/sector tide |
| Near 52-week high | Strong, well-replicated predictor (George & Hwang 2004) |
| 12-1 month window | 1-month returns tend to reverse; fits a long holding period |
| $20M/day liquidity floor | Momentum gains in illiquid names are largely eaten by costs |
| ATR trailing stop | A fixed % is noise for volatile stocks and too loose for calm ones |
| Equal score weights to start | Least over-fitted starting point |
| Fundamentals as flags, filter off | Only turned on if the backtest shows it helps |
| One agent + deterministic code | Repeatable decisions; the agent only does what code can't (MCP fetch, news, writing) |

## Sell-rule test #1 (2026-11-26, 10 stocks + SPY, 2011-2026)
Script: `src/run_exit_test.py`. Stocks: NVDA MU AAPL CAT INTC PYPL BA NKE XOM (+SPY).
- Buy-and-hold: highest average return (15.1%/yr) but average worst drop -70%.
- 20% trailing stop: 12.2%/yr, worst drop -49%; similar in 2011-19 and 2020-26.
- ATR x2.5-4 stops: too tight for a long holder (20-57 trades, ~30% invested).
- Stops helped most on stocks that later broke down (PYPL, NKE, BA); hurt on
  the biggest winners (AAPL, MU, CAT). On SPY itself, stops hurt.
- Low-volatility names (CAT, XOM) did badly with a fixed 20% stop -> volatility matters.
Next: test a wider ATR (5-6x) and a hybrid on the S&P 500 + Nasdaq 100 set
before changing the default; 10 hand-picked stocks is too small to decide.

## Known limits
- Market cap, sector, P/E, earnings are blocked in the TradingView connector
- Survivorship bias: today's index lists exclude past dropouts, flattering backtests
- No borrow cost / short interest data for short ideas

## Open questions
- "Distribution": distribution days (heavy-volume down days) or selling in stages?


