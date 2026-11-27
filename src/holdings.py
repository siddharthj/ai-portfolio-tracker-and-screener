"""Load holdings from every CSV/Excel file in settings.positions.holdings_dir.

Broker exports use different column names; we map the common ones and skip
rows that aren't positions (cash lines, totals, disclaimers). Every skipped
row and unmapped file is reported so nothing is silently lost.
"""
from __future__ import annotations
import re
from pathlib import Path
import pandas as pd

ALIASES = {
    "symbol": ["symbol", "ticker"],
    "shares": ["shares", "quantity", "qty"],
    "cost_per_share": ["cost_per_share", "average cost", "avg cost", "cost basis per share",
                       "average cost basis", "price paid"],
    "purchase_date": ["purchase_date", "acquired", "open date", "date acquired", "trade date"],
    "account": ["account", "account name", "owner"],
    "class": ["class"],
    "description": ["description", "security description", "name"],
}
TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


def _norm(c: str) -> str:
    return re.sub(r"\s+", " ", str(c).strip().lower().replace("_", " "))


def _map_columns(cols) -> dict:
    found = {}
    normed = {_norm(c): c for c in cols}
    for field, names in ALIASES.items():
        for n in names:
            if _norm(n) in normed:
                found[field] = normed[_norm(n)]
                break
    return found


def _to_number(x):
    if pd.isna(x):
        return None
    s = re.sub(r"[,$\s]", "", str(x))
    try:
        return float(s)
    except ValueError:
        return None


def load(settings: dict, root: str = ".") -> tuple[pd.DataFrame, list[str]]:
    cfg = settings["positions"]
    folder = Path(root) / cfg["holdings_dir"]
    files = sorted({f for pat in cfg["holdings_file_patterns"] for f in folder.glob(pat)})
    rows, log = [], []
    for f in files:
        raw = pd.read_excel(f) if f.suffix.lower() == ".xlsx" else pd.read_csv(f, dtype=str, index_col=False, encoding="utf-8-sig")
        cols = _map_columns(raw.columns)
        if "symbol" not in cols or "shares" not in cols:
            log.append(f"{f.name}: no symbol/shares columns found (columns: {list(raw.columns)})")
            continue
        for i, r in raw.iterrows():
            sym = str(r[cols["symbol"]]).strip().upper()
            sh = _to_number(r[cols["shares"]])
            if not TICKER.match(sym) or not sh:
                log.append(f"{f.name} row {i + 2}: skipped ({sym!r})")
                continue
            rec = {"symbol": sym, "shares": sh, "source_file": f.name}
            for k in ("cost_per_share", "purchase_date", "account", "class", "description"):
                if k in cols:
                    v = r[cols[k]]
                    rec[k] = _to_number(v) if k == "cost_per_share" else (None if pd.isna(v) else str(v).strip())
            rows.append(rec)
    if not files:
        log.append(f"no holdings files in {folder}")
    df = pd.DataFrame(rows)
    if "purchase_date" in df:
        df["purchase_date"] = pd.to_datetime(df["purchase_date"], errors="coerce", format="mixed").dt.date
    return df, log
