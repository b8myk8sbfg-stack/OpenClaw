"""Fetch OBM GetAllProduct and collapse to Product ID → STORE qty + name."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Optional

import requests
from requests.auth import HTTPBasicAuth


@dataclass(frozen=True)
class ObmProduct:
    product_id: str
    product_name: str
    store_qty: Decimal
    location: str


def _dec(value: object) -> Decimal:
    try:
        return Decimal(str(value).strip() or "0")
    except (InvalidOperation, AttributeError):
        return Decimal("0")


def load_obm_env(env_file: Path | str | None = None) -> tuple[str, str, str]:
    """Load OBM API URL/key/secret from OpenClaw .env (not committed)."""
    if env_file:
        from dotenv import load_dotenv

        load_dotenv(Path(env_file), override=False)
    base = (os.getenv("OBM_API_URL") or "").rstrip("/")
    key = os.getenv("OBM_API_KEY") or ""
    secret = os.getenv("OBM_API_SECRET") or ""
    if not base or not key or not secret:
        raise ValueError("OBM_API_URL, OBM_API_KEY, and OBM_API_SECRET are required")
    return base, key, secret


def _fetch_page(
    session: requests.Session,
    base: str,
    auth: HTTPBasicAuth,
    offset: int,
    timeout: int,
) -> dict[str, Any]:
    url = f"{base}/GetAllProduct"
    response = session.get(url, params={"offset": offset}, auth=auth, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError(f"Unexpected GetAllProduct payload type: {type(payload)}")
    if payload.get("error") not in (0, "0", None, False):
        raise RuntimeError(
            f"GetAllProduct error={payload.get('error')} msg={payload.get('error_msg')}"
        )
    return payload


def fetch_all_products(
    *,
    env_file: Path | str | None = None,
    timeout: int = 60,
    workers: int = 8,
    page_size: int = 20,
) -> list[dict[str, Any]]:
    """Paginate GetAllProduct. Offsets start at page_size (skip offset=0)."""
    base, key, secret = load_obm_env(env_file)
    auth = HTTPBasicAuth(key, secret)
    session = requests.Session()
    first = _fetch_page(session, base, auth, page_size, timeout)
    total = int(first.get("total_count") or 0)
    rows: list[dict[str, Any]] = list(first.get("data") or [])
    if total <= page_size:
        return rows

    offsets = list(range(page_size * 2, total + page_size, page_size))
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = {
            pool.submit(_fetch_page, session, base, auth, offset, timeout): offset
            for offset in offsets
        }
        for fut in as_completed(futs):
            payload = fut.result()
            rows.extend(payload.get("data") or [])
    return rows


def collapse_store_products(rows: list[dict[str, Any]]) -> dict[str, ObmProduct]:
    """
    One entry per product_id.
    Magento qty = stock_qty when location is STORE (case-insensitive); else 0.
    Name taken from any row (prefer STORE).
    """
    by_id: dict[str, ObmProduct] = {}
    for row in rows:
        pid = str(row.get("product_id") or "").strip()
        if not pid:
            continue
        name = str(row.get("product_name") or pid).strip() or pid
        location = str(row.get("location") or "").strip()
        qty = _dec(row.get("stock_qty"))
        store_qty = qty if location.upper() == "STORE" else Decimal("0")
        existing = by_id.get(pid)
        if existing is None:
            by_id[pid] = ObmProduct(pid, name, store_qty, location)
            continue
        # Prefer STORE row for qty/name when present
        if location.upper() == "STORE":
            by_id[pid] = ObmProduct(pid, name or existing.product_name, store_qty, location)
        elif not existing.product_name and name:
            by_id[pid] = ObmProduct(pid, name, existing.store_qty, existing.location)
    return by_id


def products_from_jsonl(path: Path | str) -> dict[str, ObmProduct]:
    rows: list[dict[str, Any]] = []
    with Path(path).open() as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return collapse_store_products(rows)


def write_products_jsonl(rows: list[dict[str, Any]], path: Path | str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
