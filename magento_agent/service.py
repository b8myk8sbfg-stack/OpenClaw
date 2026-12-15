from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Optional

from .client import MagentoAPIError, MagentoClient
from .input_file import UpdateRow, group_prices_from_cost


@dataclass
class PlannedUpdate:
    sku: str
    current_stock: Optional[Decimal]
    new_stock: Optional[Decimal]
    current_cost: Optional[Decimal]
    new_cost: Optional[Decimal]
    current_price: Optional[Decimal]
    new_price: Optional[Decimal]
    name: str = ""
    current_group_prices: Optional[dict] = None
    new_group_prices: Optional[dict] = None
    stock_changed: bool = False
    cost_changed: bool = False
    price_changed: bool = False
    group_prices_changed: bool = False
    warning: str = ""
    status: str = "planned"
    error: str = ""

    @property
    def changed(self) -> bool:
        return (
            self.stock_changed
            or self.cost_changed
            or self.price_changed
            or self.group_prices_changed
        )


def _large_price_warning(current: Decimal, new: Decimal, limit_percent: Decimal) -> str:
    if current == 0:
        return "Price changes from zero; manual review required" if new != 0 else ""
    percentage = abs(new - current) / current * 100
    if percentage > limit_percent:
        return f"Price changes by {percentage.quantize(Decimal('0.1'))}%"
    return ""


def _is_missing_product(exc: MagentoAPIError) -> bool:
    text = str(exc).lower()
    return exc.status_code == 404 or "doesn't exist" in text


def _quantize_prices(values: Optional[dict]) -> dict[str, Decimal]:
    quantized: dict[str, Decimal] = {}
    for group, price in (values or {}).items():
        quantized[str(group)] = Decimal(str(price)).quantize(Decimal("0.01"))
    return quantized


def build_plan(
    client: MagentoClient,
    rows: list[UpdateRow],
    large_price_percent: Decimal = Decimal("50"),
) -> list[PlannedUpdate]:
    plan: list[PlannedUpdate] = []
    for row in rows:
        item = PlannedUpdate(
            sku=row.sku,
            current_stock=None,
            new_stock=row.stock,
            current_cost=None,
            new_cost=row.cost,
            current_price=None,
            new_price=row.price,
            name=row.name or row.sku,
            new_group_prices=group_prices_from_cost(row.cost) if row.cost is not None else {},
            warning=row.warning,
        )
        try:
            current = client.get_current_values(row.sku)
            item.current_price = current.price
            item.current_stock = current.stock
            item.current_cost = current.cost
            item.current_group_prices = _quantize_prices(current.tier_prices)
            item.price_changed = row.price is not None and row.price != current.price
            item.stock_changed = row.stock is not None and row.stock != current.stock
            item.cost_changed = row.cost is not None and row.cost != current.cost
            item.group_prices_changed = _quantize_prices(item.new_group_prices) != item.current_group_prices
            if item.price_changed and row.price is not None:
                price_warning = _large_price_warning(
                    current.price, row.price, large_price_percent
                )
                item.warning = "; ".join(part for part in (item.warning, price_warning) if part)
            if not item.changed:
                item.status = "unchanged"
        except MagentoAPIError as exc:
            if _is_missing_product(exc):
                item.status = "missing"
                item.stock_changed = row.stock is not None
                item.price_changed = row.price is not None
                item.cost_changed = row.cost is not None
                item.group_prices_changed = bool(item.new_group_prices)
                item.warning = "; ".join(
                    part
                    for part in (item.warning, "SKU not in Magento; will be created")
                    if part
                )
                if not item.changed:
                    item.status = "error"
                    item.error = "SKU not in Magento and no stock, cost, or price to create"
            else:
                item.status = "error"
                item.error = str(exc)
        plan.append(item)
    return plan


def apply_plan(
    client: MagentoClient,
    plan: list[PlannedUpdate],
    *,
    allow_large_price_changes: bool = False,
) -> None:
    for index, item in enumerate(plan, start=1):
        if item.status == "error" or not item.changed:
            continue
        catalog_blocked = (
            item.status != "missing"
            and "Price changes" in item.warning
            and item.price_changed
            and not allow_large_price_changes
        )
        try:
            if item.status == "missing":
                client.create_product(
                    sku=item.sku,
                    name=item.name or item.sku,
                    price=item.new_price,
                    quantity=item.new_stock,
                    cost=item.new_cost,
                )
                if item.new_group_prices:
                    client.update_group_prices(item.sku, item.new_group_prices)
                item.status = "created"
            else:
                if not catalog_blocked:
                    if item.cost_changed and item.new_cost is not None:
                        client.update_cost(item.sku, item.new_cost)
                    if item.price_changed and item.new_price is not None:
                        client.update_price(item.sku, item.new_price)
                    if item.stock_changed and item.new_stock is not None:
                        client.update_stock(item.sku, item.new_stock)
                if item.group_prices_changed and item.new_group_prices:
                    client.update_group_prices(item.sku, item.new_group_prices)
                if catalog_blocked:
                    item.status = "blocked"
                    item.error = (
                        f"{item.warning}; use --allow-large-price-changes after review"
                    )
                else:
                    item.status = "applied"
        except MagentoAPIError as exc:
            item.status = "error"
            item.error = str(exc)
        if index % 25 == 0:
            print(f"Processed {index}/{len(plan)}")


def _json_value(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return value


def write_report(
    plan: list[PlannedUpdate],
    report_dir: str | Path,
    *,
    mode: str,
) -> tuple[Path, Path]:
    directory = Path(report_dir)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = directory / f"magento_{mode}_{stamp}"
    json_path = base.with_suffix(".json")
    csv_path = base.with_suffix(".csv")

    records = [
        {key: _json_value(value) for key, value in asdict(item).items()}
        for item in plan
    ]
    json_path.write_text(json.dumps(records, indent=2), encoding="utf-8")
    fieldnames = list(records[0].keys()) if records else [
        "sku",
        "current_stock",
        "new_stock",
        "current_cost",
        "new_cost",
        "current_price",
        "new_price",
        "name",
        "stock_changed",
        "cost_changed",
        "price_changed",
        "warning",
        "status",
        "error",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)
    return json_path, csv_path
