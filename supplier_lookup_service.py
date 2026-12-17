"""
Supplier lookup for Magento empty-search / quote CTA (Phase 1).

Wraps existing OpenClaw SMC portal + Parker/Burkert list helpers.
Does not create Magento SKUs or invent sellable stock.
"""

from __future__ import annotations

import os
import re
from typing import Any

from dotenv import load_dotenv

load_dotenv()

VERSION = "v1.0-SUPPLIER-LOOKUP-P1"

# Brands Magento may send on the explicit "Check suppliers" CTA.
SUPPORTED_BRANDS = frozenset({
    "SMC",
    "PARKER",
    "LEGRIS",
    "RECTUS",
    "PARFLEX",
    "BURKERT",
    "BÜRKERT",
})

PARKER_FAMILY = frozenset({"PARKER", "LEGRIS", "RECTUS", "PARFLEX"})


def _canonical_brand(brand: str | None) -> str:
    value = str(brand or "").strip().upper().replace("BÜRKERT", "BURKERT")
    return value or "UNKNOWN"


def _parse_qty(qty: Any) -> int:
    try:
        value = int(qty)
    except (TypeError, ValueError):
        return 1
    return value if value > 0 else 1


def _normalize_query_and_brand(
    query: str = "",
    brand: str | None = None,
    sku: str = "",
) -> tuple[str, str]:
    """Return (part_no, brand) using OpenClaw brand-prefix rules only."""
    raw = str(query or sku or "").strip()
    declared = _canonical_brand(brand)

    try:
        from inquiry_extraction_helper import normalize_inquiry_item
    except ImportError:
        return raw.upper(), declared

    # Prefer explicit brand + query; also accept brand-prefixed tokens in query.
    part_source = raw or str(sku or "").strip()
    brand_u, part_u = normalize_inquiry_item(declared, part_source)
    if not part_u and sku:
        brand_u, part_u = normalize_inquiry_item(brand_u, str(sku).strip())
    return part_u or part_source.upper(), brand_u


def _row_to_response(row: dict[str, Any], *, part: str, brand: str) -> dict[str, Any]:
    price = row.get("price")
    lt = row.get("lt")
    price_str = None if price in (None, "", "[TBC]") else str(price)
    lt_str = None if lt in (None, "", "[TBC]") else str(lt)
    source = str(row.get("source") or "")
    needs = bool(row.get("needs_supplier")) or price_str is None or lt_str is None

    if price_str and lt_str and not needs:
        status = "quoted"
    elif source or brand != "UNKNOWN":
        status = "needs_quote"
    else:
        status = "not_found"

    notes_parts: list[str] = []
    if row.get("moq_applied"):
        notes_parts.append(
            f"MOQ applied ({row.get('requested_qty')} → {row.get('qty')})"
        )
    elif int(row.get("moq") or 0) > 1:
        notes_parts.append(f"MOQ {row.get('moq')}")
    if row.get("replacement_part"):
        notes_parts.append(f"Replacement for {row.get('obsolete_original') or part}")
    if status == "quoted":
        notes_parts.append("Indicative dealer quote — request confirmation via WhatsApp")

    return {
        "status": status,
        "brand": str(row.get("brand") or brand or "UNKNOWN"),
        "part": str(row.get("customer_part") or row.get("pid") or part),
        "price_rm": price_str,
        "lead_time": lt_str,
        "source": source or None,
        "notes": "; ".join(notes_parts) if notes_parts else None,
        "qty": int(row.get("qty") or 1),
    }


def _needs_quote_response(part: str, brand: str, notes: str) -> dict[str, Any]:
    return {
        "status": "needs_quote",
        "brand": brand or "UNKNOWN",
        "part": part,
        "price_rm": None,
        "lead_time": None,
        "source": None,
        "notes": notes,
        "qty": None,
    }


def _not_found_response(part: str, brand: str, notes: str) -> dict[str, Any]:
    return {
        "status": "not_found",
        "brand": brand or "UNKNOWN",
        "part": part,
        "price_rm": None,
        "lead_time": None,
        "source": None,
        "notes": notes,
        "qty": None,
    }


def lookup_supplier(
    *,
    query: str = "",
    brand: str | None = None,
    sku: str = "",
    qty: Any = 1,
) -> dict[str, Any]:
    """
    Run SMC / Parker / Burkert routing used by OpenClaw RFQs.

    Locked P1 rules:
    - SMC portal only when brand is SMC (or SMC- prefix stripped to brand SMC).
    - Bare SMC part numbers without brand → needs_quote (no PN recognizer).
    - No Magento catalog create.
    """
    qty_i = _parse_qty(qty)
    part_no, brand_u = _normalize_query_and_brand(query=query, brand=brand, sku=sku)

    if not part_no or not re.search(r"[A-Z0-9]", part_no, re.I):
        return _not_found_response("", brand_u, "Empty or invalid query")

    # --- SMC (explicit brand only) ---
    if brand_u == "SMC":
        try:
            from openclaw_inquiry_engine import _try_smc_portal_row
        except ImportError:
            return _needs_quote_response(
                part_no, "SMC", "SMC portal helper unavailable — request quote via WhatsApp"
            )
        row = _try_smc_portal_row(
            part_no,
            qty_i,
            desc=f"SMC {part_no}",
            brand="SMC",
            search_context=str(query or part_no),
        )
        if row:
            return _row_to_response(row, part=part_no, brand="SMC")
        return _needs_quote_response(
            part_no, "SMC", "No SMC portal hit — request quote via WhatsApp"
        )

    # --- Parker family (or part present in offline DB) ---
    try_parker = brand_u in PARKER_FAMILY or brand_u == "UNKNOWN"
    if try_parker:
        try:
            from openclaw_inquiry_engine import _try_parker_price_list_row
        except ImportError:
            _try_parker_price_list_row = None  # type: ignore

        if _try_parker_price_list_row:
            parker_brand = brand_u if brand_u in PARKER_FAMILY else "PARKER"
            # UNKNOWN: helper still succeeds if lookup_parker_entry finds the part.
            row = _try_parker_price_list_row(
                part_no,
                qty_i,
                desc=f"{parker_brand} {part_no}",
                brand=parker_brand if brand_u in PARKER_FAMILY else brand_u,
                search_context=str(query or part_no),
            )
            if row and row.get("price") not in (None, "", "[TBC]"):
                return _row_to_response(row, part=part_no, brand=str(row.get("brand") or "PARKER"))
            if brand_u in PARKER_FAMILY:
                return _needs_quote_response(
                    part_no,
                    brand_u,
                    "No Parker price-list hit — request quote via WhatsApp",
                )

    # --- Burkert (brand or numeric article ID shape) ---
    try:
        from inquiry_extraction_helper import looks_like_burkert_article_id
    except ImportError:
        looks_like_burkert_article_id = lambda _: False  # noqa: E731

    if brand_u == "BURKERT" or looks_like_burkert_article_id(part_no):
        try:
            from openclaw_inquiry_engine import _try_burkert_price_list_row
        except ImportError:
            return _needs_quote_response(
                part_no, "BURKERT", "Burkert helper unavailable — request quote via WhatsApp"
            )
        row = _try_burkert_price_list_row(
            part_no,
            qty_i,
            desc=f"BURKERT {part_no}",
            brand="BURKERT",
            search_context=str(query or part_no),
            burkert_id=part_no if looks_like_burkert_article_id(part_no) else "",
        )
        if row and row.get("price") not in (None, "", "[TBC]"):
            return _row_to_response(row, part=part_no, brand="BURKERT")
        return _needs_quote_response(
            part_no, "BURKERT", "No Burkert price-list hit — request quote via WhatsApp"
        )

    if brand_u != "UNKNOWN" and brand_u in {b.replace("BÜRKERT", "BURKERT") for b in SUPPORTED_BRANDS}:
        return _needs_quote_response(
            part_no, brand_u, "No supplier list/portal hit — request quote via WhatsApp"
        )

    # Bare part with no usable brand (includes bare SMC without brand chip).
    return _needs_quote_response(
        part_no,
        brand_u,
        "Select a brand chip (SMC / Parker / Burkert) or request quote via WhatsApp. "
        "Bare SMC part numbers are not auto-detected.",
    )


def health_payload() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "openclaw-supplier-lookup",
        "version": VERSION,
        "brands": sorted({b.replace("BÜRKERT", "BURKERT") for b in SUPPORTED_BRANDS}),
        "smc_portal_enabled": os.getenv("SMC_PORTAL_ENABLED", "1").strip().lower()
        not in ("0", "false", "no", "off"),
    }
