"""
Async supplier-lookup jobs for slow sources (SMC portal).

Magento polls GET/POST job status instead of holding a single HTTP request
through a multi-minute Chrome scrape (which previously timed out as TBC).
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any

from supplier_lookup_service import lookup_supplier

_JOBS: dict[str, dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()
_JOB_TTL_SEC = 600.0


def _now() -> float:
    return time.time()


def _prune_locked() -> None:
    cutoff = _now() - _JOB_TTL_SEC
    stale = [jid for jid, job in _JOBS.items() if float(job.get("updated_at") or 0) < cutoff]
    for jid in stale:
        _JOBS.pop(jid, None)


def start_supplier_job(
    *,
    query: str = "",
    brand: str | None = None,
    sku: str = "",
    qty: Any = 1,
) -> dict[str, Any]:
    """Start a background lookup; return in_progress payload with job_id."""
    job_id = uuid.uuid4().hex
    part = str(query or sku or "").strip()
    brand_u = str(brand or "UNKNOWN").strip().upper() or "UNKNOWN"
    payload = {
        "status": "in_progress",
        "job_id": job_id,
        "brand": brand_u,
        "part": part,
        "cost_rm": None,
        "price_rm": None,
        "lead_time": None,
        "source": "SMC_PORTAL" if brand_u == "SMC" else None,
        "notes": "Checking SMC dealer portal — please wait.",
        "qty": None,
        "markup_applied": False,
        "poll_after_ms": 1500,
        "created_at": _now(),
        "updated_at": _now(),
    }
    with _JOBS_LOCK:
        _prune_locked()
        _JOBS[job_id] = dict(payload)

    def _run() -> None:
        try:
            result = lookup_supplier(query=query, brand=brand, sku=sku, qty=qty)
        except Exception as exc:  # noqa: BLE001
            result = {
                "status": "needs_quote",
                "brand": brand_u,
                "part": part,
                "cost_rm": None,
                "price_rm": None,
                "lead_time": None,
                "source": None,
                "notes": f"Lookup error — please request quote via WhatsApp ({type(exc).__name__})",
                "qty": None,
                "markup_applied": False,
            }
        result = dict(result)
        result["job_id"] = job_id
        with _JOBS_LOCK:
            result["updated_at"] = _now()
            _JOBS[job_id] = result

    threading.Thread(target=_run, name=f"supplier-job-{job_id[:8]}", daemon=True).start()
    return payload


def get_supplier_job(job_id: str) -> dict[str, Any]:
    jid = str(job_id or "").strip()
    with _JOBS_LOCK:
        _prune_locked()
        job = _JOBS.get(jid)
        if not job:
            return {
                "status": "not_found",
                "job_id": jid,
                "brand": "UNKNOWN",
                "part": "",
                "cost_rm": None,
                "price_rm": None,
                "lead_time": None,
                "source": None,
                "notes": "Unknown or expired supplier job — try Check suppliers again.",
                "qty": None,
                "markup_applied": False,
            }
        out = dict(job)
    # Clients should keep polling while in_progress.
    if out.get("status") == "in_progress":
        out["poll_after_ms"] = int(out.get("poll_after_ms") or 1500)
        out["notes"] = out.get("notes") or "Still checking suppliers — please wait."
    return out
