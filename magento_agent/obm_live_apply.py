#!/usr/bin/env python3
"""Apply OBM→Magento sync plan to LIVE Magento. Writes audit JSONL. Soft-fail per SKU."""

from __future__ import annotations

import csv
import json
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import quote

from magento_agent.client import MagentoAPIError, MagentoClient, magento_url_key
from magento_agent.config import MagentoConfig
from magento_agent.input_file import group_prices_from_cost, selling_price_from_cost

STORE = Path(
    "/Users/evon/Library/Application Support/Cursor/AgentStores/"
    "cursor_agent_stores/bc-8cac94e1-36c7-4f27-b087-411f39adf166/files"
)
DATA = STORE / "internal/obm-magento-dry-run-data"
AUDIT = STORE / "internal/obm-magento-apply-data"
AUDIT.mkdir(parents=True, exist_ok=True)


def money(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def log_line(path: Path, obj: dict) -> None:
    with path.open("a") as f:
        f.write(json.dumps(obj, default=str) + "\n")


def update_name(client: MagentoClient, sku: str, name: str) -> None:
    client._request(
        "PUT",
        f"products/{quote(sku, safe='')}",
        json={"product": {"sku": sku, "name": (name or sku)[:255]}},
    )


def disable_product(client: MagentoClient, sku: str) -> None:
    client._request(
        "PUT",
        f"products/{quote(sku, safe='')}",
        json={"product": {"sku": sku, "status": 2}},
    )


def apply_existing(client: MagentoConfig | MagentoClient) -> dict:
    client = MagentoClient(MagentoConfig.from_env("magento_agent/.env"))
    audit = AUDIT / "apply_existing.jsonl"
    if audit.exists():
        audit.unlink()

    names = list(csv.DictReader((DATA / "update_name.csv").open()))
    costs = list(csv.DictReader((DATA / "update_cost.csv").open()))
    qtys = list(csv.DictReader((DATA / "update_qty.csv").open()))
    # price derived with cost; use update_price for catalog price + tiers when cost present
    cost_by_sku = {r["sku"]: Decimal(str(r["new"])) for r in costs if r.get("new")}
    qty_by_sku = {r["sku"]: Decimal(str(r["new"])) for r in qtys if r.get("new") != ""}
    name_by_sku = {r["sku"]: r["new"] for r in names}

    skus = sorted(set(cost_by_sku) | set(qty_by_sku) | set(name_by_sku))
    ok = err = 0
    for i, sku in enumerate(skus, 1):
        try:
            if sku in name_by_sku:
                update_name(client, sku, name_by_sku[sku])
            if sku in cost_by_sku:
                cost = cost_by_sku[sku]
                client.update_cost(sku, cost)
                price = selling_price_from_cost(cost)
                client.update_price(sku, price)
                client.update_group_prices(sku, group_prices_from_cost(cost))
            if sku in qty_by_sku:
                client.update_stock(sku, qty_by_sku[sku])
            log_line(audit, {"sku": sku, "status": "ok", "phase": "update"})
            ok += 1
        except Exception as e:
            log_line(
                audit,
                {
                    "sku": sku,
                    "status": "error",
                    "phase": "update",
                    "error": str(e),
                    "trace": traceback.format_exc()[-500:],
                },
            )
            err += 1
        if i % 50 == 0 or i == len(skus):
            print(f"updates {i}/{len(skus)} ok={ok} err={err}", flush=True)
    return {"update_skus": len(skus), "ok": ok, "err": err}


def apply_disables() -> dict:
    client = MagentoClient(MagentoConfig.from_env("magento_agent/.env"))
    audit = AUDIT / "apply_disable.jsonl"
    if audit.exists():
        audit.unlink()
    rows = list(csv.DictReader((DATA / "disable_orphans.csv").open()))
    ok = err = skip = 0
    for i, row in enumerate(rows, 1):
        sku = row["sku"]
        # only disable if currently enabled in dry-run snapshot; still attempt all orphans
        try:
            disable_product(client, sku)
            log_line(audit, {"sku": sku, "status": "ok", "phase": "disable"})
            ok += 1
        except MagentoAPIError as e:
            log_line(audit, {"sku": sku, "status": "error", "phase": "disable", "error": str(e)})
            err += 1
        except Exception as e:
            log_line(audit, {"sku": sku, "status": "error", "phase": "disable", "error": str(e)})
            err += 1
        if i % 100 == 0 or i == len(rows):
            print(f"disables {i}/{len(rows)} ok={ok} err={err}", flush=True)
    return {"disable_total": len(rows), "ok": ok, "err": err, "skip": skip}


def _create_one(sku: str, name: str, qty: Decimal, cost: Decimal | None) -> dict:
    client = MagentoClient(MagentoConfig.from_env("magento_agent/.env"))
    price = selling_price_from_cost(cost) if cost is not None and cost > 0 else None
    try:
        client.create_product(
            sku=sku,
            name=name or sku,
            price=price,  # None → 0.0 in client → CALL TO INQUIRE / no invented markup
            quantity=qty,
            cost=cost if cost is not None and cost > 0 else None,
        )
        if cost is not None and cost > 0:
            client.update_group_prices(sku, group_prices_from_cost(cost))
        return {"sku": sku, "status": "ok", "phase": "create", "inquire": price is None}
    except MagentoAPIError as e:
        # already exists → treat as ok-ish update path skip
        msg = str(e).lower()
        if e.status_code == 400 and ("already exists" in msg or "same sku" in msg):
            return {"sku": sku, "status": "exists", "phase": "create"}
        return {"sku": sku, "status": "error", "phase": "create", "error": str(e)}
    except Exception as e:
        return {"sku": sku, "status": "error", "phase": "create", "error": str(e)}


def apply_creates(workers: int = 8, resume: bool = True) -> dict:
    audit = AUDIT / "apply_create.jsonl"
    done: set[str] = set()
    if resume and audit.exists():
        for line in audit.read_text().splitlines():
            try:
                o = json.loads(line)
            except Exception:
                continue
            if o.get("status") in {"ok", "exists"}:
                done.add(o["sku"])
    else:
        if audit.exists():
            audit.unlink()

    rows = list(csv.DictReader((DATA / "creates.csv").open()))
    pending = []
    for r in rows:
        sku = r["sku"]
        if sku in done:
            continue
        qty = Decimal(str(r["qty"] or 0))
        cost = Decimal(str(r["cost"])) if (r.get("cost") or "").strip() else None
        pending.append((sku, r["name"], qty, cost))

    print(f"creates pending={len(pending)} already_done={len(done)} workers={workers}", flush=True)
    ok = err = exists = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {
            ex.submit(_create_one, sku, name, qty, cost): sku
            for sku, name, qty, cost in pending
        }
        n = 0
        for fut in as_completed(futs):
            n += 1
            result = fut.result()
            log_line(audit, result)
            st = result.get("status")
            if st == "ok":
                ok += 1
            elif st == "exists":
                exists += 1
            else:
                err += 1
            if n % 100 == 0 or n == len(futs):
                rate = n / max(time.time() - t0, 1)
                print(
                    f"creates {n}/{len(futs)} ok={ok} exists={exists} err={err} {rate:.1f}/s",
                    flush=True,
                )
    return {
        "create_pending": len(pending),
        "ok": ok,
        "exists": exists,
        "err": err,
        "previously_done": len(done),
    }


def main() -> None:
    print("=== APPLY EXISTING UPDATES ===", flush=True)
    u = apply_existing(None)
    print("updates", u, flush=True)
    Path(AUDIT / "phase_updates.json").write_text(json.dumps(u, indent=2))

    print("=== APPLY DISABLE ORPHANS ===", flush=True)
    d = apply_disables()
    print("disables", d, flush=True)
    Path(AUDIT / "phase_disables.json").write_text(json.dumps(d, indent=2))

    print("=== APPLY CREATES ===", flush=True)
    c = apply_creates(workers=8, resume=True)
    print("creates", c, flush=True)
    Path(AUDIT / "phase_creates.json").write_text(json.dumps(c, indent=2))

    summary = {"updates": u, "disables": d, "creates": c, "finished_at": time.time()}
    Path(AUDIT / "apply_summary.json").write_text(json.dumps(summary, indent=2))
    print("DONE", summary, flush=True)


if __name__ == "__main__":
    main()
