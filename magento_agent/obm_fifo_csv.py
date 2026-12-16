"""Parse OBM Stock FIFO Costing CSV exports (Average Cost B/A)."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterator, Optional


@dataclass(frozen=True)
class FifoCostRow:
    stock_code: str
    stock_name: str
    category: str
    average_cost: Optional[Decimal]  # None = blank; 0 allowed


_DATE_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{2,4}$")


def _dec(value: object) -> Optional[Decimal]:
    text = str(value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _is_stock_header(cols: list[str]) -> bool:
    if len(cols) < 4:
        return False
    idx, code = cols[0].strip(), cols[1].strip()
    if not code or not idx.isdigit():
        return False
    # Transaction rows start with empty col0 and a date in col1
    if _DATE_RE.match(code):
        return False
    return True


def parse_fifo_costing_csv(path: Path | str) -> dict[str, FifoCostRow]:
    """
    Return Stock Code → last Average Cost (B/A) from an OBM Stock FIFO Cost Report CSV.

    Letterhead + multi-row header, then repeating:
      header: #, Stock Code, blank, Stock Name, blank, Category
      optional txn rows: blank, Date, Type, Doc, Qty(A), Cost(B), Avg(B/A)
    """
    path = Path(path)
    products: dict[str, FifoCostRow] = {}
    current_code: Optional[str] = None
    current_name = ""
    current_cat = ""
    current_avg: Optional[Decimal] = None

    def _commit() -> None:
        nonlocal current_code, current_name, current_cat, current_avg
        if not current_code:
            return
        products[current_code] = FifoCostRow(
            stock_code=current_code,
            stock_name=current_name,
            category=current_cat,
            average_cost=current_avg,
        )
        current_code = None
        current_name = ""
        current_cat = ""
        current_avg = None

    with path.open("r", encoding="utf-8-sig", newline="", errors="replace") as handle:
        reader = csv.reader(handle)
        for raw in reader:
            cols = [c.strip() for c in raw]
            if not any(cols):
                continue
            joined = ",".join(cols).lower()
            if "stock fifo cost" in joined or joined.startswith("criteria"):
                continue
            if cols[0].lower() in {"#", "no"} and "stock" in joined:
                continue
            if _is_stock_header(cols):
                _commit()
                current_code = cols[1].strip()
                current_name = (cols[3].strip() if len(cols) > 3 else "") or current_code
                current_cat = cols[5].strip() if len(cols) > 5 else ""
                current_avg = None
                continue
            if current_code and len(cols) >= 7 and (not cols[0]) and _DATE_RE.match(cols[1]):
                avg = _dec(cols[6])
                if avg is not None:
                    current_avg = avg
                continue
        _commit()
    return products


def find_latest_fifo_csv(inbox: Path | str, pattern: str = "*.csv") -> Optional[Path]:
    """Newest CSV in inbox (by mtime). Prefers files that look like Stock FIFO Cost Report."""
    inbox = Path(inbox)
    if not inbox.is_dir():
        return None
    candidates = sorted(inbox.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        return None
    for path in candidates:
        try:
            head = path.read_text(encoding="utf-8-sig", errors="replace")[:4000].lower()
        except OSError:
            continue
        if "stock fifo cost" in head or "average cost" in head:
            return path
    return candidates[0]


def iter_positive_costs(products: dict[str, FifoCostRow]) -> Iterator[tuple[str, Decimal]]:
    for code, row in products.items():
        if row.average_cost is not None and row.average_cost > 0:
            yield code, row.average_cost
