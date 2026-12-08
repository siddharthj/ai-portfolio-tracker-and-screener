"""Load holdings from every CSV/Excel file in settings.positions.holdings_dir.

Broker exports use different column names; we map the common ones and skip
rows that aren't positions (cash lines, totals, disclaimers). Every skipped
row and unmapped file is reported so nothing is silently lost.
"""
from __future__ import annotations
import datetime as dt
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
                if not parse_option(sym):          # options are read by load_options()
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


# Broker option symbols, e.g. "-NVDA261218C160" = NVDA, 18 Dec 2026, $160 call.
# The leading "-" is the broker's option marker, not the position side: the side
# comes from the quantity column (negative = sold / written).
OPTION = re.compile(r"^-?([A-Z][A-Z.]{0,5})(\d{2})(\d{2})(\d{2})([CP])(\d+(?:\.\d+)?)$")
FILE_DATE = re.compile(r"([A-Z][a-z]{2})-(\d{1,2})-(\d{4})")


def parse_option(sym: str) -> dict | None:
    m = OPTION.match(str(sym).strip().upper())
    if not m:
        return None
    u, yy, mm, dd, cp, k = m.groups()
    try:
        exp = dt.date(2000 + int(yy), int(mm), int(dd))
    except ValueError:
        return None
    return {"underlying": u, "expiry": exp.isoformat(), "kind": "call" if cp == "C" else "put", "strike": float(k)}


def file_date(f: Path) -> dt.date:
    """Date in a broker file name such as Portfolio_Positions_Nov-27-2026.csv, else the file's modified date."""
    m = FILE_DATE.search(f.name)
    if m:
        try:
            return dt.datetime.strptime("-".join(m.groups()), "%b-%d-%Y").date()
        except ValueError:
            pass
    return dt.date.fromtimestamp(f.stat().st_mtime)


def _files(settings: dict, root: str) -> list[Path]:
    cfg = settings["positions"]
    folder = Path(root) / cfg["holdings_dir"]
    return sorted({f for pat in cfg["holdings_file_patterns"] for f in folder.glob(pat)})


def load_options(settings: dict, root: str = ".") -> list[dict]:
    """Option positions from the same broker files. contracts > 0 = bought, < 0 = sold."""
    out = []
    for f in _files(settings, root):
        raw = pd.read_excel(f) if f.suffix.lower() == ".xlsx" else pd.read_csv(f, dtype=str, index_col=False, encoding="utf-8-sig")
        cols = _map_columns(raw.columns)
        if "symbol" not in cols or "shares" not in cols:
            continue
        for _, r in raw.iterrows():
            o = parse_option(r[cols["symbol"]])
            n = _to_number(r[cols["shares"]])
            if o and n:
                out.append({**o, "contracts": int(n), "source_file": f.name})
    return out


def as_of(settings: dict, root: str = ".") -> str | None:
    """Date of the newest holdings file (positions can be older than today's prices)."""
    files = _files(settings, root)
    return max(file_date(f) for f in files).isoformat() if files else None


if __name__ == "__main__":
    # Tickers the run needs prices for: stock holdings plus option underlyings (RUNBOOK step 4).
    import sys, yaml
    sys.path.insert(0, str(Path(__file__).parent))
    import config
    s = config.load()
    df, _ = load(s)
    tickers = set(df["symbol"]) if len(df) else set()
    tickers |= {o["underlying"] for o in load_options(s)}
    print(" ".join(sorted(tickers)))
