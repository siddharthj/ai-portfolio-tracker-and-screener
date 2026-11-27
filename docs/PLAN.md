# Plan

Status: design approved in principle; build not started.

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

## Known limits
- Market cap, sector, P/E, earnings are blocked in the TradingView connector
- Survivorship bias: today's index lists exclude past dropouts, flattering backtests
- No borrow cost / short interest data for short ideas

## Open questions
- "Distribution": distribution days (heavy-volume down days) or selling in stages?


