"""
Supplier lookup for Magento empty-search / quote CTA (Phase 1).

Returns raw dealer/portal cost (no OpenClaw OPENCLAW_MARKUP_DIVISOR).
Magento Robomatics_SupplierBridge applies Magento catalog markup
(cost / markup_divisor, default 0.6 = MAGENTO_MARKUP_DIVISOR).

Does not create Magento SKUs or invent sellable stock.
"""

from __future__ import annotations

import os
import re
from typing import Any

from dotenv import load_dotenv

load_dotenv()

VERSION = "v1.1-SUPPLIER-LOOKUP-COST-ONLY"

# Brands Magento may send on the explicit "Check suppliers" CTA.
SUPPORTED_BRANDS = frozenset({
    "SMC",
    "PARKER",
    "LEGRIS",
    "RECTUS",
    "PARFLEX",
    "BURKERT",
    "BÜRKERT",
    "MARKEM",
    "MARKEM-IMAJE",
    "IMAJE",
})

PARKER_FAMILY = frozenset({"PARKER", "LEGRIS", "RECTUS", "PARFLEX"})
MARKEM_FAMILY = frozenset({"MARKEM", "MARKEM-IMAJE", "IMAJE", "MARKEM IMAJE"})


def _canonical_brand(brand: str | None) -> str:
    value = str(brand or "").strip().upper().replace("BÜRKERT", "BURKERT")
    value = value.replace("_", "-")
    if value in {"MARKEM IMAJE", "MARKEMIMAJE"} or (
        "MARKEM" in value.replace("-", " ") and "IMAJE" in value.replace("-", " ")
    ):
        return "MARKEM"
    if value in {"MARKEM-IMAJE", "IMAJE", "MARKEM"}:
        return "MARKEM"
    return value or "UNKNOWN"


def _parse_qty(qty: Any) -> int:
    try:
        value = int(qty)
    except (TypeError, ValueError):
        return 1
    return value if value > 0 else 1


def _format_rm(amount: float | None) -> str | None:
    if amount is None:
        return None
    try:
        value = float(amount)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return f"{value:.2f}"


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

    part_source = raw or str(sku or "").strip()
    brand_u, part_u = normalize_inquiry_item(declared, part_source)
    if not part_u and sku:
        brand_u, part_u = normalize_inquiry_item(brand_u, str(sku).strip())
    return part_u or part_source.upper(), brand_u


def _quoted_cost_response(
    *,
    brand: str,
    part: str,
    cost_rm: float,
    lead_time: str | None,
    source: str,
    qty: int,
    notes: str | None = None,
) -> dict[str, Any]:
    cost_str = _format_rm(cost_rm)
    lt_str = None if lead_time in (None, "", "[TBC]") else str(lead_time)
    if not cost_str or not lt_str:
        return {
            "status": "needs_quote",
            "brand": brand,
            "part": part,
            "cost_rm": cost_str,
            "price_rm": None,
            "lead_time": lt_str,
            "source": source,
            "notes": notes or "Incomplete supplier quote — request via WhatsApp",
            "qty": qty,
            "markup_applied": False,
        }

    note = notes or (
        "Raw dealer/portal cost (no OpenClaw markup). "
        "Magento applies catalog markup for storefront display."
    )
    return {
        "status": "quoted",
        "brand": brand,
        "part": part,
        # cost_rm = un-marked-up dealer/portal price for Magento to mark up.
        "cost_rm": cost_str,
        # price_rm left null so Magento is the only markup layer for this bridge.
        "price_rm": None,
        "lead_time": lt_str,
        "source": source,
        "notes": note,
        "qty": qty,
        "markup_applied": False,
    }


def _needs_quote_response(part: str, brand: str, notes: str) -> dict[str, Any]:
    return {
        "status": "needs_quote",
        "brand": brand or "UNKNOWN",
        "part": part,
        "cost_rm": None,
        "price_rm": None,
        "lead_time": None,
        "source": None,
        "notes": notes,
        "qty": None,
        "markup_applied": False,
    }


def _not_found_response(part: str, brand: str, notes: str) -> dict[str, Any]:
    return {
        "status": "not_found",
        "brand": brand or "UNKNOWN",
        "part": part,
        "cost_rm": None,
        "price_rm": None,
        "lead_time": None,
        "source": None,
        "notes": notes,
        "qty": None,
        "markup_applied": False,
    }


def _lookup_smc_cost(part_no: str, qty: int, search_context: str) -> dict[str, Any] | None:
    """Portal/list cost only — markup_divisor=1.0; prefer net_price even if cache has sell."""
    try:
        import smc_portal_lookup as smc_mod
    except ImportError:
        return None

    use_cache = os.getenv("SMC_PORTAL_USE_CACHE", "0").strip().lower() in (
        "1", "true", "yes", "on",
    )
    quote = smc_mod.lookup_smc_quote(
        part_no,
        qty=qty,
        markup_divisor=1.0,
        search_context=search_context,
        allow_cache=use_cache,
    )
    if not quote:
        return None

    cost = quote.get("net_price")
    try:
        cost_f = float(cost) if cost is not None else 0.0
    except (TypeError, ValueError):
        cost_f = 0.0
    if cost_f <= 0:
        return None

    return _quoted_cost_response(
        brand="SMC",
        part=str(quote.get("smc_part") or part_no),
        cost_rm=cost_f,
        lead_time=str(quote.get("lt") or ""),
        source=str(quote.get("source") or "SMC_PORTAL"),
        qty=int(quote.get("qty") or qty),
    )


def _lookup_parker_cost(part_no: str, qty: int, brand: str, search_context: str) -> dict[str, Any] | None:
    try:
        import parker_price_list as parker_mod
    except ImportError:
        return None

    brand_u = _canonical_brand(brand)
    if not parker_mod.is_parker_family_brand(brand_u):
        if not parker_mod.lookup_parker_entry(part_no, log_miss=False):
            return None

    quote = parker_mod.lookup_parker_quote(
        part_no,
        qty=qty,
        brand=brand_u if parker_mod.is_parker_family_brand(brand_u) else "PARKER",
        search_context=search_context,
    )
    if not quote:
        return None

    # nett_price = list after supplier discount, before OpenClaw sell markup.
    cost = quote.get("nett_price")
    try:
        cost_f = float(cost) if cost is not None else 0.0
    except (TypeError, ValueError):
        cost_f = 0.0
    if cost_f <= 0:
        return None

    return _quoted_cost_response(
        brand=str(quote.get("brand") or "PARKER"),
        part=part_no,
        cost_rm=cost_f,
        lead_time=str(quote.get("lt") or ""),
        source=str(quote.get("source") or "PARKER_PRICE_LIST"),
        qty=int(quote.get("qty") or qty),
    )


def _lookup_markem_cost(part_no: str, qty: int, search_context: str) -> dict[str, Any] | None:
    """Markem-Imaje list price as cost_rm — Magento applies guest/staff markup rules."""
    try:
        import markem_imaje_price_list as markem_mod
    except ImportError:
        return None

    quote = markem_mod.lookup_markem_imaje_quote(
        part_no,
        qty=qty,
        search_context=search_context,
    )
    if not quote:
        return None

    cost = quote.get("list_price")
    try:
        cost_f = float(cost) if cost is not None else 0.0
    except (TypeError, ValueError):
        cost_f = 0.0
    if cost_f <= 0:
        return None

    return _quoted_cost_response(
        brand="MARKEM",
        part=str(quote.get("material_key") or part_no),
        cost_rm=cost_f,
        lead_time=str(quote.get("lt") or ""),
        source=str(quote.get("source") or "MARKEM_IMAJE_PRICE_LIST"),
        qty=int(quote.get("qty") or qty),
        notes=(
            "Markem-Imaje list price as cost (no OpenClaw markup). "
            "Magento applies catalog markup for storefront display."
        ),
    )


def _lookup_burkert_cost(
    part_no: str,
    qty: int,
    search_context: str,
    burkert_id: str = "",
) -> dict[str, Any] | None:
    try:
        import burkert_price_list as burkert_mod
        from inquiry_extraction_helper import looks_like_burkert_article_id
    except ImportError:
        return None

    effective_id = burkert_id or (part_no if looks_like_burkert_article_id(part_no) else "")
    # markup_divisor=1.0 → price == net; still read net_price explicitly.
    quote = burkert_mod.lookup_burkert_quote(
        part_no,
        qty=qty,
        markup_divisor=1.0,
        search_context=search_context,
        burkert_id=effective_id,
    )
    if not quote:
        return None

    cost = quote.get("net_price")
    try:
        cost_f = float(cost) if cost is not None else 0.0
    except (TypeError, ValueError):
        cost_f = 0.0
    if cost_f <= 0:
        return None

    return _quoted_cost_response(
        brand="BURKERT",
        part=part_no,
        cost_rm=cost_f,
        lead_time=str(quote.get("lt") or ""),
        source=str(quote.get("source") or "BURKERT_PRICE_LIST"),
        qty=int(quote.get("qty") or qty),
    )


def lookup_supplier(
    *,
    query: str = "",
    brand: str | None = None,
    sku: str = "",
    qty: Any = 1,
) -> dict[str, Any]:
    """
    Run SMC / Parker / Burkert / Markem-Imaje routing for Magento.

    Returns raw cost_rm (no OPENCLAW_MARKUP_DIVISOR). Magento marks up for display.

    Locked P1 rules:
    - SMC portal only when brand is SMC (or SMC- prefix).
    - Bare SMC part numbers without brand → needs_quote (no PN recognizer).
    - No Magento catalog create.
    """
    qty_i = _parse_qty(qty)
    part_no, brand_u = _normalize_query_and_brand(query=query, brand=brand, sku=sku)
    brand_u = _canonical_brand(brand_u)
    search_context = str(query or part_no)

    if not part_no or not re.search(r"[A-Z0-9]", part_no, re.I):
        return _not_found_response("", brand_u, "Empty or invalid query")

    if brand_u == "SMC":
        row = _lookup_smc_cost(part_no, qty_i, search_context)
        if row:
            return row
        return _needs_quote_response(
            part_no, "SMC", "No SMC portal hit — request quote via WhatsApp"
        )

    try_parker = brand_u in PARKER_FAMILY or brand_u == "UNKNOWN"
    if try_parker:
        row = _lookup_parker_cost(part_no, qty_i, brand_u, search_context)
        if row:
            return row
        if brand_u in PARKER_FAMILY:
            return _needs_quote_response(
                part_no,
                brand_u,
                "No Parker price-list hit — request quote via WhatsApp",
            )

    try_markem = brand_u in MARKEM_FAMILY or brand_u == "MARKEM"
    if try_markem:
        row = _lookup_markem_cost(part_no, qty_i, search_context)
        if row:
            return row
        return _needs_quote_response(
            part_no,
            "MARKEM",
            "No Markem-Imaje price-list hit — request quote via WhatsApp",
        )

    try:
        from inquiry_extraction_helper import looks_like_burkert_article_id
        from markem_imaje_price_list import looks_like_markem_imaje_material
    except ImportError:
        looks_like_burkert_article_id = lambda _: False  # noqa: E731
        looks_like_markem_imaje_material = lambda _: False  # noqa: E731

    # Auto-detect Markem material keys when no brand chip (ENM… / long numeric).
    if brand_u == "UNKNOWN" and looks_like_markem_imaje_material(part_no):
        row = _lookup_markem_cost(part_no, qty_i, search_context)
        if row:
            return row

    if brand_u == "BURKERT" or looks_like_burkert_article_id(part_no):
        row = _lookup_burkert_cost(
            part_no,
            qty_i,
            search_context,
            burkert_id=part_no if looks_like_burkert_article_id(part_no) else "",
        )
        if row:
            return row
        return _needs_quote_response(
            part_no, "BURKERT", "No Burkert price-list hit — request quote via WhatsApp"
        )

    supported = {
        b.replace("BÜRKERT", "BURKERT").replace("MARKEM-IMAJE", "MARKEM")
        for b in SUPPORTED_BRANDS
    } | {"MARKEM"}
    if brand_u != "UNKNOWN" and brand_u in supported:
        return _needs_quote_response(
            part_no, brand_u, "No supplier list/portal hit — request quote via WhatsApp"
        )

    return _needs_quote_response(
        part_no,
        brand_u,
        "Select a brand chip (SMC / Parker / Burkert / Markem) or request quote via WhatsApp. "
        "Bare SMC part numbers are not auto-detected.",
    )


def health_payload() -> dict[str, Any]:
    brands = {
        b.replace("BÜRKERT", "BURKERT").replace("MARKEM-IMAJE", "MARKEM")
        for b in SUPPORTED_BRANDS
    }
    brands.discard("IMAJE")
    return {
        "ok": True,
        "service": "openclaw-supplier-lookup",
        "version": VERSION,
        "brands": sorted(brands),
        "returns_cost_only": True,
        "smc_portal_enabled": os.getenv("SMC_PORTAL_ENABLED", "1").strip().lower()
        not in ("0", "false", "no", "off"),
    }
