# Holdings folder (contents are never committed)

Drop one or more CSV or Excel files here — broker exports work as-is.
Everything in this folder except this README is git-ignored.

Recognised columns (any of the names, case-insensitive):

| Field | Accepted column names | Required |
|---|---|---|
| symbol | symbol, ticker | yes |
| shares | shares, quantity, qty | yes |
| cost per share | cost_per_share, average cost, avg cost, cost basis per share, price paid | recommended |
| purchase date | purchase_date, acquired, open date, date acquired, trade date | recommended (the 5% trailing stop is measured from the highest close since this date) |
| account | account, account name, owner | optional (e.g. you / spouse) |
| class | class | optional: `blue_chip` or `speculative` to override the automatic sorting |

Minimal example:

```
account,symbol,shares,cost_per_share,purchase_date,class
me,NVDA,50,120.00,2025-03-14,
spouse,ANT,10,310.00,2026-11-19,speculative
```

Rows without a recognisable symbol and share count (cash, totals, footers in
broker exports) are skipped and listed in the run log.
