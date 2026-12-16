#!/usr/bin/env python3
"""
Incremental OBM → Magento catalog sync.

OBM is master. Default is dry-run (no Magento writes). Pass --apply to write.
Creates only missing OBM IDs (not a full re-create). Updates name/qty/cost;
CALL TO INQUIRE (price 0, no invented markup) when creating without cost > 0.
Disables Magento orphans not present in OBM.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from dotenv import load_dotenv

from magento_agent.client import MagentoAPIError, MagentoClient
from magento_agent.config import MagentoConfig
from magento_agent.input_file import group_prices_from_cost, selling_price_from_cost
from magento_agent.obm_fifo_csv import FifoCostRow, find_latest_fifo_csv, parse_fifo_costing_csv
from magento_agent.obm_products import (
    ObmProduct,
    collapse_store_products,
    fetch_all_products,
    products_from_jsonl,
    write_products_jsonl,
)

DEFAULT_FIFO_INBOX = Path("/Users/evon/Robo_eStore/magento/fifo_inbox")
DEFAULT_ORPHAN_ALLOWLIST = Path("/Users/evon/Robo_eStore/magento/obm_orphan_allowlist.txt")
DEFAULT_REPORT_DIR = Path(__file__).with_name("reports") / "obm_sync"


def load_orphan_allowlist(path: Path | str | None) -> set[str]:
    """SKUs that must never be disabled as OBM orphans (one SKU per line; # comments OK)."""
    if not path:
        return set()
    p = Path(path)
    if not p.is_file():
        return set()
    skus: set[str] = set()
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        skus.add(text)
    return skus


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _same_money(a: Optional[Decimal], b: Optional[Decimal]) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return money(a) == money(b)


def _same_qty(a: Optional[Decimal], b: Optional[Decimal]) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return Decimal(str(a)) == Decimal(str(b))


@dataclass
class MagentoSnapshot:
    sku: str
    name: Optional[str]
    qty: Optional[Decimal]
    cost: Optional[Decimal]
    status: Optional[int] = None


@dataclass
class SyncAction:
    sku: str
    action: str  # create|update|disable|skip
    fields: dict[str, Any] = field(default_factory=dict)
    reason: str = ""


@dataclass
class SyncPlan:
    creates: list[SyncAction]
    updates: list[SyncAction]
    disables: list[SyncAction]
    unchanged: int
    fifo_path: Optional[str]
    obm_count: int
    magento_count: int
    fifo_with_cost: int


def load_magento_snapshot_mysql(env: dict[str, str] | None = None) -> Optional[dict[str, MagentoSnapshot]]:
    """Fast local read of sku/name/qty/cost/status from Magento DB. None if unavailable."""
    env = env or os.environ
    host = env.get("MAGENTO_DB_HOST", "127.0.0.1")
    db = env.get("MAGENTO_DB_NAME", "magento_local")
    user = env.get("MAGENTO_DB_USER", "root")
    password = env.get("MAGENTO_DB_PASSWORD", "")
    sql = r"""
SET NAMES utf8mb4;
SELECT @name:=attribute_id FROM eav_attribute
 WHERE attribute_code='name'
   AND entity_type_id=(SELECT entity_type_id FROM eav_entity_type WHERE entity_type_code='catalog_product');
SELECT @cost:=attribute_id FROM eav_attribute
 WHERE attribute_code='cost'
   AND entity_type_id=(SELECT entity_type_id FROM eav_entity_type WHERE entity_type_code='catalog_product');
SELECT @status:=attribute_id FROM eav_attribute
 WHERE attribute_code='status'
   AND entity_type_id=(SELECT entity_type_id FROM eav_entity_type WHERE entity_type_code='catalog_product');
SELECT cpe.sku,
       COALESCE(n.value, '') AS name,
       COALESCE(csi.qty, 0) AS qty,
       c.value AS cost,
       s.value AS status
FROM catalog_product_entity cpe
LEFT JOIN catalog_product_entity_varchar n
  ON n.entity_id=cpe.entity_id AND n.attribute_id=@name AND n.store_id=0
LEFT JOIN catalog_product_entity_decimal c
  ON c.entity_id=cpe.entity_id AND c.attribute_id=@cost AND c.store_id=0
LEFT JOIN catalog_product_entity_int s
  ON s.entity_id=cpe.entity_id AND s.attribute_id=@status AND s.store_id=0
LEFT JOIN cataloginventory_stock_item csi
  ON csi.product_id=cpe.entity_id AND csi.stock_id=1;
"""
    cmd = ["mysql", f"-h{host}", f"-u{user}", db, "-N", "-B"]
    if password:
        cmd.append(f"-p{password}")
    try:
        proc = subprocess.run(cmd, input=sql, text=True, capture_output=True, check=False)
    except FileNotFoundError:
        return None
    if proc.returncode != 0:
        return None
    out: dict[str, MagentoSnapshot] = {}
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        sku, name, qty_s, cost_s, status_s = parts[0], parts[1], parts[2], parts[3], parts[4]
        if not sku or sku.startswith("@"):
            continue
        cost = None
        if cost_s not in ("", "NULL", "None"):
            try:
                cost = Decimal(cost_s)
            except Exception:
                cost = None
        status = None
        if status_s not in ("", "NULL"):
            try:
                status = int(status_s)
            except Exception:
                status = None
        try:
            qty = Decimal(qty_s or "0")
        except Exception:
            qty = Decimal("0")
        out[sku] = MagentoSnapshot(sku=sku, name=name, qty=qty, cost=cost, status=status)
    return out or None


def build_sync_plan(
    obm: dict[str, ObmProduct],
    fifo: dict[str, FifoCostRow],
    magento: dict[str, MagentoSnapshot],
    *,
    orphan_allowlist: set[str] | None = None,
    disable_orphans: bool = True,
) -> SyncPlan:
    creates: list[SyncAction] = []
    updates: list[SyncAction] = []
    disables: list[SyncAction] = []
    unchanged = 0
    magento_skus = set(magento)
    allow = orphan_allowlist or set()

    for sku in sorted(magento_skus - set(obm)):
        snap = magento[sku]
        if not disable_orphans or sku in allow:
            unchanged += 1  # keep Magento-only catalog (allowlisted / orphans off)
            continue
        if snap.status == 2:
            unchanged += 1  # already disabled orphan
            continue
        disables.append(SyncAction(sku=sku, action="disable", reason="orphan_not_in_obm"))

    for sku, product in sorted(obm.items()):
        fifo_row = fifo.get(sku)
        cost = fifo_row.average_cost if fifo_row else None
        cost_positive = cost is not None and cost > 0
        name = product.product_name or (fifo_row.stock_name if fifo_row else sku) or sku
        qty = product.store_qty

        if sku not in magento_skus:
            # Skip control-char Stock Codes OBM sometimes emits (0x7F etc.)
            if any(ord(ch) < 32 for ch in sku):
                unchanged += 1
                continue
            creates.append(
                SyncAction(
                    sku=sku,
                    action="create",
                    fields={
                        "name": name,
                        "qty": str(qty),
                        "cost": str(cost) if cost_positive else None,
                        "inquire": not cost_positive,
                    },
                )
            )
            continue

        snap = magento[sku]
        fields: dict[str, Any] = {}
        # None on snapshot means unknown (REST-only list) — skip that field.
        if snap.name is not None and name and name != snap.name:
            fields["name"] = name
        if snap.qty is not None and not _same_qty(snap.qty, qty):
            fields["qty"] = str(qty)
        if (
            snap.cost is not None
            and cost_positive
            and not _same_money(snap.cost, cost)
        ):
            fields["cost"] = str(cost)
            fields["price"] = str(selling_price_from_cost(cost))
        elif snap.cost is None and cost_positive:
            # Unknown current cost but FIFO present — push cost (safe incremental).
            fields["cost"] = str(cost)
            fields["price"] = str(selling_price_from_cost(cost))
        # Re-enable if OBM product was previously disabled
        if snap.status == 2:
            fields["status"] = 1
        if fields:
            updates.append(SyncAction(sku=sku, action="update", fields=fields))
        else:
            unchanged += 1

    return SyncPlan(
        creates=creates,
        updates=updates,
        disables=disables,
        unchanged=unchanged,
        fifo_path=None,
        obm_count=len(obm),
        magento_count=len(magento_skus),
        fifo_with_cost=sum(
            1 for row in fifo.values() if row.average_cost is not None and row.average_cost > 0
        ),
    )

def _disable_via_mysql(skus: list[str], env: dict[str, str]) -> dict[str, int]:
    """Set status=2 at store_id=0 via local Magento DB (handles slash SKUs / sticky status)."""
    host = env.get("MAGENTO_DB_HOST", "127.0.0.1")
    name = env.get("MAGENTO_DB_NAME", "magento_local")
    user = env.get("MAGENTO_DB_USER", "root")
    password = env.get("MAGENTO_DB_PASSWORD", "")
    if not skus:
        return {"ok": 0, "err": 0}

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("'", "''")

    vals = ",\n".join(f"'{esc(s)}'" for s in skus)
    sql = f"""SET NAMES utf8mb4;
SELECT @sid:=attribute_id FROM eav_attribute
WHERE attribute_code='status'
AND entity_type_id=(SELECT entity_type_id FROM eav_entity_type WHERE entity_type_code='catalog_product');
UPDATE catalog_product_entity_int cpei
INNER JOIN catalog_product_entity cpe ON cpe.entity_id=cpei.entity_id
SET cpei.value=2
WHERE cpei.attribute_id=@sid AND cpei.store_id=0 AND cpe.sku IN ({vals});
SELECT ROW_COUNT();
"""
    cmd = ["mysql", f"-h{host}", f"-u{user}", name, "-N"]
    if password:
        cmd.append(f"-p{password}")
    try:
        proc = subprocess.run(
            cmd,
            input=sql,
            text=True,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return {"ok": 0, "err": len(skus), "error": "mysql_not_found"}
    if proc.returncode != 0:
        return {"ok": 0, "err": len(skus), "error": proc.stderr[-500:]}
    return {"ok": len(skus), "err": 0, "mysql_out": proc.stdout.strip()[-80:]}


def apply_plan(
    client: MagentoClient,
    plan: SyncPlan,
    *,
    workers: int = 6,
    use_mysql_disable: bool = True,
    audit_dir: Path,
) -> dict[str, Any]:
    audit_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {
        "creates": {"ok": 0, "err": 0, "exists": 0},
        "updates": {"ok": 0, "err": 0},
        "disables": {"ok": 0, "err": 0},
    }

    create_log = audit_dir / "apply_create.jsonl"
    update_log = audit_dir / "apply_update.jsonl"
    disable_log = audit_dir / "apply_disable.jsonl"

    def log(path: Path, obj: dict) -> None:
        with path.open("a") as handle:
            handle.write(json.dumps(obj, default=str) + "\n")

    # Updates first (existing catalog)
    for action in plan.updates:
        sku = action.sku
        try:
            fields = action.fields
            if "name" in fields:
                client.update_name(sku, fields["name"])
            if fields.get("status") == 1:
                client._request(
                    "PUT",
                    f"products/{quote(sku, safe='')}",
                    json={"product": {"sku": sku, "status": 1}},
                )
            if "cost" in fields and fields["cost"]:
                cost = Decimal(str(fields["cost"]))
                client.update_cost(sku, cost)
                price = selling_price_from_cost(cost)
                client.update_price(sku, price)
                client.update_group_prices(sku, group_prices_from_cost(cost))
            if "qty" in fields:
                client.update_stock(sku, Decimal(str(fields["qty"])))
            log(update_log, {"sku": sku, "status": "ok", "fields": fields})
            summary["updates"]["ok"] += 1
        except Exception as exc:
            log(
                update_log,
                {
                    "sku": sku,
                    "status": "error",
                    "error": str(exc),
                    "trace": traceback.format_exc()[-400:],
                },
            )
            summary["updates"]["err"] += 1
    # Creates (new OBM IDs only)
    def _create(action: SyncAction) -> dict:
        sku = action.sku
        name = action.fields.get("name") or sku
        qty = Decimal(str(action.fields.get("qty") or "0"))
        cost_raw = action.fields.get("cost")
        cost = Decimal(str(cost_raw)) if cost_raw else None
        price = selling_price_from_cost(cost) if cost is not None and cost > 0 else None
        try:
            client.create_product(
                sku=sku,
                name=name,
                price=price,
                quantity=qty,
                cost=cost if cost is not None and cost > 0 else None,
            )
            if cost is not None and cost > 0:
                client.update_group_prices(sku, group_prices_from_cost(cost))
            return {"sku": sku, "status": "ok", "inquire": price is None}
        except MagentoAPIError as exc:
            msg = str(exc).lower()
            if exc.status_code == 400 and ("already exists" in msg or "same sku" in msg):
                return {"sku": sku, "status": "exists"}
            return {"sku": sku, "status": "error", "error": str(exc)}
        except Exception as exc:
            return {"sku": sku, "status": "error", "error": str(exc)}

    if plan.creates:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futs = [pool.submit(_create, action) for action in plan.creates]
            for fut in as_completed(futs):
                result = fut.result()
                log(create_log, result)
                st = result.get("status")
                if st == "ok":
                    summary["creates"]["ok"] += 1
                elif st == "exists":
                    summary["creates"]["exists"] += 1
                else:
                    summary["creates"]["err"] += 1

    # Disables
    disable_skus = [a.sku for a in plan.disables]
    if disable_skus and use_mysql_disable:
        db_result = _disable_via_mysql(disable_skus, os.environ)
        if db_result.get("err") == 0:
            for sku in disable_skus:
                log(disable_log, {"sku": sku, "status": "ok", "via": "mysql"})
            summary["disables"]["ok"] = len(disable_skus)
            summary["disables"]["mysql"] = db_result
            return summary
        summary["disables"]["mysql_fallback_error"] = db_result

    for sku in disable_skus:
        try:
            client.disable_product(sku)
            log(disable_log, {"sku": sku, "status": "ok", "via": "rest"})
            summary["disables"]["ok"] += 1
        except Exception as exc:
            log(disable_log, {"sku": sku, "status": "error", "error": str(exc)})
            summary["disables"]["err"] += 1

    return summary


def write_plan_report(plan: SyncPlan, report_dir: Path, mode: str) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = report_dir / f"obm_sync_{mode}_{stamp}.json"
    payload = {
        "mode": mode,
        "fifo_path": plan.fifo_path,
        "obm_count": plan.obm_count,
        "magento_count": plan.magento_count,
        "fifo_with_cost": plan.fifo_with_cost,
        "unchanged": plan.unchanged,
        "create_count": len(plan.creates),
        "update_count": len(plan.updates),
        "disable_count": len(plan.disables),
        "creates_sample": [asdict(a) for a in plan.creates[:20]],
        "updates_sample": [asdict(a) for a in plan.updates[:50]],
        "disables_sample": [asdict(a) for a in plan.disables[:20]],
        "creates": [asdict(a) for a in plan.creates],
        "updates": [asdict(a) for a in plan.updates],
        "disables": [asdict(a) for a in plan.disables],
    }
    path.write_text(json.dumps(payload, indent=2, default=str))
    # slim csv summary
    csv_path = report_dir / f"obm_sync_{mode}_{stamp}.csv"
    with csv_path.open("w") as handle:
        handle.write("action,sku,fields,reason\n")
        for action in plan.creates + plan.updates + plan.disables:
            fields = json.dumps(action.fields, default=str).replace('"', '""')
            handle.write(f'{action.action},{action.sku},"{fields}",{action.reason}\n')
    return path


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="OBM→Magento incremental catalog sync")
    p.add_argument(
        "--apply",
        action="store_true",
        help="Write changes to Magento (default: dry-run)",
    )
    p.add_argument(
        "--confirm",
        default="",
        help="Required with --apply; must be exactly APPLY",
    )
    p.add_argument(
        "--fifo-inbox",
        default=str(DEFAULT_FIFO_INBOX),
        help="Directory watched for Stock FIFO Costing CSV exports",
    )
    p.add_argument("--fifo-csv", default="", help="Explicit FIFO CSV path (overrides inbox)")
    p.add_argument(
        "--obm-env",
        default=str(Path(__file__).resolve().parents[1] / ".env"),
        help="OpenClaw .env with OBM_API_* (never commit secrets)",
    )
    p.add_argument(
        "--magento-env",
        default=str(Path(__file__).with_name(".env")),
        help="magento_agent/.env with Magento OAuth",
    )
    p.add_argument("--obm-jsonl", default="", help="Skip API; load GetAllProduct JSONL snapshot")
    p.add_argument("--save-obm-jsonl", default="", help="Write fetched GetAllProduct rows to JSONL")
    p.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR))
    p.add_argument("--workers", type=int, default=6)
    p.add_argument(
        "--max-creates",
        type=int,
        default=5000,
        help="Safety cap on creates per run (0 = unlimited)",
    )
    p.add_argument(
        "--no-mysql-disable",
        action="store_true",
        help="Disable orphans via REST only (default tries local Magento MySQL first)",
    )
    p.add_argument(
        "--rest-snapshot",
        action="store_true",
        help="Force Magento SKU list via REST (skip local MySQL snapshot)",
    )
    p.add_argument(
        "--orphan-allowlist",
        default=str(DEFAULT_ORPHAN_ALLOWLIST),
        help="Text file of Magento SKUs that must never be disabled as OBM orphans",
    )
    p.add_argument(
        "--no-disable-orphans",
        action="store_true",
        help="Never disable Magento SKUs missing from OBM (overrides allowlist need)",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.apply and args.confirm != "APPLY":
        print("ERROR: --apply requires --confirm APPLY", file=sys.stderr)
        return 2

    load_dotenv(Path(args.obm_env), override=False)
    load_dotenv(Path(args.magento_env), override=False)

    # OBM products
    if args.obm_jsonl:
        print(f"Loading OBM snapshot {args.obm_jsonl}", flush=True)
        obm = products_from_jsonl(args.obm_jsonl)
    else:
        print("Fetching OBM GetAllProduct…", flush=True)
        rows = fetch_all_products(env_file=args.obm_env, workers=args.workers)
        if args.save_obm_jsonl:
            write_products_jsonl(rows, args.save_obm_jsonl)
            print(f"Wrote {args.save_obm_jsonl}", flush=True)
        obm = collapse_store_products(rows)
    print(f"OBM products: {len(obm)}", flush=True)

    # FIFO CSV
    fifo_path: Optional[Path] = Path(args.fifo_csv) if args.fifo_csv else None
    if fifo_path is None:
        fifo_path = find_latest_fifo_csv(args.fifo_inbox)
    if fifo_path is None or not fifo_path.is_file():
        print(
            f"ERROR: No FIFO CSV found. Drop a Stock FIFO Costing export into {args.fifo_inbox}",
            file=sys.stderr,
        )
        return 2
    print(f"FIFO CSV: {fifo_path}", flush=True)
    fifo = parse_fifo_costing_csv(fifo_path)
    print(
        f"FIFO stock codes: {len(fifo)} with_cost>0: "
        f"{sum(1 for r in fifo.values() if r.average_cost and r.average_cost > 0)}",
        flush=True,
    )

    config = MagentoConfig.from_env(args.magento_env)
    client = MagentoClient(config)

    magento: dict[str, MagentoSnapshot] = {}
    if not args.rest_snapshot:
        print("Loading Magento snapshot via MySQL…", flush=True)
        snap = load_magento_snapshot_mysql()
        if snap:
            magento = snap
            print(f"Magento SKUs (MySQL): {len(magento)}", flush=True)
    if not magento:
        print("Listing Magento SKUs via REST…", flush=True)
        for sku in client.list_all_skus():
            magento[sku] = MagentoSnapshot(sku=sku, name=None, qty=None, cost=None)
        print(f"Magento SKUs (REST): {len(magento)}", flush=True)
        print(
            "NOTE: REST snapshot has no qty/cost/name — updates limited; prefer MySQL.",
            flush=True,
        )

    allowlist = load_orphan_allowlist(args.orphan_allowlist)
    disable_orphans = not args.no_disable_orphans
    # Env override: OBM_SYNC_DISABLE_ORPHANS=0|false turns off orphan disable
    env_flag = (os.getenv("OBM_SYNC_DISABLE_ORPHANS") or "1").strip().lower()
    if env_flag in {"0", "false", "no", "off"}:
        disable_orphans = False
    print(
        f"Orphan policy: disable_orphans={disable_orphans} allowlist={len(allowlist)} "
        f"({args.orphan_allowlist})",
        flush=True,
    )

    plan = build_sync_plan(
        obm,
        fifo,
        magento,
        orphan_allowlist=allowlist,
        disable_orphans=disable_orphans,
    )
    plan.fifo_path = str(fifo_path)
    if args.max_creates and len(plan.creates) > args.max_creates:
        print(
            f"ERROR: {len(plan.creates)} creates exceed --max-creates {args.max_creates}. "
            "Raise the cap only after review (full catalog load should be rare).",
            file=sys.stderr,
        )
        mode = "dry_run_blocked"
        report = write_plan_report(plan, Path(args.report_dir), mode)
        print(f"Report: {report}")
        return 3

    mode = "apply" if args.apply else "dry_run"
    report = write_plan_report(plan, Path(args.report_dir), mode)
    print(
        f"Plan: create={len(plan.creates)} update={len(plan.updates)} "
        f"disable={len(plan.disables)} unchanged={plan.unchanged}",
        flush=True,
    )
    print(f"Report: {report}", flush=True)

    if not args.apply:
        print("DRY RUN ONLY: Magento was not changed.", flush=True)
        return 0

    audit = Path(args.report_dir) / f"apply_{time.strftime('%Y%m%d_%H%M%S')}"
    print(f"Applying → {audit}", flush=True)
    summary = apply_plan(
        client,
        plan,
        workers=args.workers,
        use_mysql_disable=not args.no_mysql_disable,
        audit_dir=audit,
    )
    summary_path = audit / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, default=str))
    print("APPLY summary:", json.dumps(summary), flush=True)
    errs = (
        summary["creates"]["err"]
        + summary["updates"]["err"]
        + summary["disables"]["err"]
    )
    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
