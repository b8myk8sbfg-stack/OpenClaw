from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Optional

import pandas as pd


HEADER_ALIASES = {
    "sku": "sku",
    "stock code": "sku",
    "stock": "stock",
    "qty": "stock",
    "total qty": "stock",
    "price": "price",
    "cost": "cost",
    "unit cost": "cost",
    "fifo": "cost",
    "fifo cost": "cost",
    "stock name": "name",
    "name": "name",
}


@dataclass(frozen=True)
class UpdateRow:
    row_number: int
    sku: str
    stock: Optional[Decimal]
    price: Optional[Decimal]
    cost: Optional[Decimal] = None
    warning: str = ""
    name: str = ""


def _normalize_header(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _decimal(value: object, field: str, row_number: int) -> Optional[Decimal]:
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none"}:
        return None
    text = text.replace(",", "")
    try:
        result = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"Row {row_number}: invalid {field} value {value!r}") from exc
    if result < 0:
        raise ValueError(f"Row {row_number}: {field} cannot be negative")
    return result


def selling_price_from_cost(
    cost: Decimal,
    markup_divisor: Decimal = Decimal("0.6"),
) -> Decimal:
    if markup_divisor <= 0:
        raise ValueError("markup divisor must be positive")
    return (cost / markup_divisor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# Catalog/General price uses MAGENTO_MARKUP_DIVISOR (0.6). These are Magento
# customer-group prices. RoboCEO uses divisor 1, i.e. FIFO cost itself.
GROUP_PRICE_DIVISORS = {
    "END USER": Decimal("0.7"),
    "Retailer": Decimal("0.75"),
    "Wholesale": Decimal("0.8"),
    "RoboCEO": Decimal("1"),
}


def group_prices_from_cost(cost: Decimal) -> dict[str, Decimal]:
    return {
        group: selling_price_from_cost(cost, divisor)
        for group, divisor in GROUP_PRICE_DIVISORS.items()
    }


def _read_raw_frame(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        frame = pd.read_csv(path, header=None, dtype=str, keep_default_na=False)
    elif suffix in {".xlsx", ".xls"}:
        frame = pd.read_excel(path, header=None, dtype=str, keep_default_na=False)
    else:
        raise ValueError("Input must be a .csv, .xlsx, or .xls file")
    return frame.fillna("")


def _header_map(cells: list[object]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for index, cell in enumerate(cells):
        alias = HEADER_ALIASES.get(_normalize_header(cell))
        if alias and alias not in mapping.values():
            mapping[index] = alias
    return mapping


def _find_header(frame: pd.DataFrame) -> tuple[int, dict[int, str]]:
    for index, raw in frame.iterrows():
        mapping = _header_map(list(raw))
        if "sku" in mapping.values() and (
            "stock" in mapping.values()
            or "price" in mapping.values()
            or "cost" in mapping.values()
        ):
            return int(index), mapping
    raise ValueError("Input requires a 'sku' column and stock, cost, and/or price")


def _cell(row: pd.Series, mapping: dict[int, str], field: str) -> str:
    for index, name in mapping.items():
        if name == field:
            return str(row.iloc[index]).strip() if index < len(row) else ""
    return ""


def load_updates(
    path: str | Path,
    markup_divisor: Decimal = Decimal("0.6"),
) -> list[UpdateRow]:
    source = Path(path)
    if not source.is_file():
        raise ValueError(f"Input file does not exist: {source}")

    frame = _read_raw_frame(source)
    header_index, mapping = _find_header(frame)

    updates: list[UpdateRow] = []
    seen: set[str] = set()
    for index, raw in frame.iloc[header_index + 1 :].iterrows():
        row_number = int(index) + 1
        sku = _cell(raw, mapping, "sku")
        if not sku or _normalize_header(sku) in HEADER_ALIASES:
            continue

        stock = _decimal(_cell(raw, mapping, "stock"), "stock", row_number)
        price = _decimal(_cell(raw, mapping, "price"), "price", row_number)
        cost = _decimal(_cell(raw, mapping, "cost"), "cost", row_number)
        warning = ""

        if cost == 0:
            cost = None
            warning = "FIFO cost is 0; cost and selling price not updated"
        elif cost is not None and price is None:
            price = selling_price_from_cost(cost, markup_divisor)

        if stock is None and price is None and cost is None:
            continue
        if sku in seen:
            raise ValueError(f"Row {row_number}: duplicate SKU {sku!r}")
        seen.add(sku)
        name = _cell(raw, mapping, "name") or sku
        updates.append(UpdateRow(row_number, sku, stock, price, cost, warning, name))

    if not updates:
        raise ValueError("Input contains no stock, cost, or price updates")
    return updates
