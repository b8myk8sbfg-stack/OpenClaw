from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from pathlib import Path

from .client import MagentoClient
from .config import MagentoConfig
from .input_file import load_updates
from .service import apply_plan, build_plan, write_report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Dry-run-first Magento stock, FIFO cost, and price updater"
    )
    parser.add_argument(
        "input_file",
        help="CSV or Excel file: Magento sku/stock/price, or OBM Stock Value Report",
    )
    parser.add_argument(
        "--env-file",
        default=str(Path(__file__).with_name(".env")),
        help="Magento credentials file",
    )
    parser.add_argument(
        "--report-dir",
        default=str(Path(__file__).with_name("reports")),
        help="Directory for JSON and CSV audit reports",
    )
    parser.add_argument(
        "--markup-divisor",
        type=Decimal,
        default=None,
        help="Selling price = FIFO cost / divisor (default MAGENTO_MARKUP_DIVISOR or 0.6)",
    )
    parser.add_argument(
        "--large-price-percent",
        type=Decimal,
        default=Decimal("50"),
        help="Warn when a price changes by more than this percentage",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Only process the first N input rows (0 = all)",
    )
    parser.add_argument("--apply", action="store_true", help="Write planned changes")
    parser.add_argument(
        "--confirm",
        default="",
        help="Required with --apply; must be exactly APPLY",
    )
    parser.add_argument(
        "--allow-large-price-changes",
        action="store_true",
        help="Apply price changes that exceed the safety threshold",
    )
    return parser


def _display(plan: list) -> None:
    print("\nSKU | STOCK (current -> new) | COST | PRICE (current -> new) | STATUS")
    print("-" * 110)
    for item in plan:
        stock = f"{item.current_stock} -> {item.new_stock}" if item.new_stock is not None else "-"
        cost = f"{item.current_cost} -> {item.new_cost}" if item.new_cost is not None else "-"
        price = f"{item.current_price} -> {item.new_price}" if item.new_price is not None else "-"
        note = item.error or item.warning
        print(f"{item.sku} | {stock} | {cost} | {price} | {item.status}")
        if note:
            print(f"  ! {note}")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.apply and args.confirm != "APPLY":
            raise ValueError("--apply requires --confirm APPLY")
        if args.limit < 0:
            raise ValueError("--limit cannot be negative")

        config = MagentoConfig.from_env(args.env_file)
        divisor = (
            args.markup_divisor if args.markup_divisor is not None else config.markup_divisor
        )
        rows = load_updates(args.input_file, markup_divisor=divisor)
        if args.limit:
            rows = rows[: args.limit]
        if len(rows) > config.max_updates:
            raise ValueError(
                f"Input has {len(rows)} updates; safety limit is {config.max_updates}"
            )

        client = MagentoClient(config)
        client.ensure_customer_group("RoboCEO")
        plan = build_plan(client, rows, args.large_price_percent)
        mode = "dry_run"
        if args.apply:
            apply_plan(
                client,
                plan,
                allow_large_price_changes=args.allow_large_price_changes,
            )
            mode = "apply"

        _display(plan)
        json_path, csv_path = write_report(plan, args.report_dir, mode=mode)
        changed = sum(item.changed for item in plan)
        created = sum(item.status in {"missing", "created"} for item in plan)
        errors = sum(item.status in {"error", "blocked"} for item in plan)
        print(
            f"\nRows: {len(plan)} | Changed: {changed} | "
            f"Create: {created} | Errors/blocked: {errors}"
        )
        print(f"Reports: {json_path} and {csv_path}")
        if not args.apply:
            print("DRY RUN ONLY: Magento was not changed.")
        return 1 if errors else 0
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
