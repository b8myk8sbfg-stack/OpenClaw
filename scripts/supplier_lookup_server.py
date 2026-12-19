#!/usr/bin/env python3
"""
Local OpenClaw HTTP API for Magento supplier fallback (Phase 1).

  GET  /health
  POST /v1/supplier-lookup          — sync lookup, or async start when async=1 / brand=SMC
  GET  /v1/supplier-lookup/jobs/<id>
  POST /v1/supplier-lookup/jobs     — body {job_id} poll (same auth as lookup)

Auth: request must come from loopback (unless OPENCLAW_SUPPLIER_LOOKUP_ALLOW_REMOTE=1)
      AND Authorization: Bearer <OPENCLAW_SUPPLIER_LOOKUP_SECRET>
      or header X-OpenClaw-Supplier-Secret: <secret>

Env (names only — set values in .env, never commit):
  OPENCLAW_SUPPLIER_LOOKUP_SECRET
  OPENCLAW_SUPPLIER_LOOKUP_HOST   (default 127.0.0.1)
  OPENCLAW_SUPPLIER_LOOKUP_PORT   (default 9787)
  SMC_PORTAL_IDLE_LOGOUT_SECONDS  (default 60)
"""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(os.getenv("OPENCLAW_BASE_DIR", "/Users/evon/OpenClaw"))
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env", override=False)
except ImportError:
    pass

from supplier_lookup_jobs import get_supplier_job, start_supplier_job  # noqa: E402
from supplier_lookup_service import health_payload, lookup_supplier  # noqa: E402

HOST = os.getenv("OPENCLAW_SUPPLIER_LOOKUP_HOST", "127.0.0.1").strip() or "127.0.0.1"
PORT = int(os.getenv("OPENCLAW_SUPPLIER_LOOKUP_PORT", "9787"))
SECRET = os.getenv("OPENCLAW_SUPPLIER_LOOKUP_SECRET", "").strip()
ALLOW_REMOTE = os.getenv("OPENCLAW_SUPPLIER_LOOKUP_ALLOW_REMOTE", "0").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
# Brands that start an async job by default (slow portal / Chrome).
ASYNC_BRANDS = {
    b.strip().upper()
    for b in os.getenv("OPENCLAW_SUPPLIER_ASYNC_BRANDS", "SMC").split(",")
    if b.strip()
}


def log(message: str) -> None:
    print(f"[supplier-lookup] {message}", flush=True)


def _client_is_local(handler: BaseHTTPRequestHandler) -> bool:
    host = (handler.client_address[0] or "").strip()
    return host in {"127.0.0.1", "::1", "localhost"}


def _extract_secret(handler: BaseHTTPRequestHandler) -> str:
    auth = handler.headers.get("Authorization", "") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (handler.headers.get("X-OpenClaw-Supplier-Secret") or "").strip()


def _authorized(handler: BaseHTTPRequestHandler) -> bool:
    if not SECRET:
        log("WARN: OPENCLAW_SUPPLIER_LOOKUP_SECRET is not set; rejecting")
        return False
    if not ALLOW_REMOTE and not _client_is_local(handler):
        return False
    provided = _extract_secret(handler)
    if not provided:
        return False
    # Constant-time-ish compare
    if len(provided) != len(SECRET):
        return False
    result = 0
    for a, b in zip(provided, SECRET):
        result |= ord(a) ^ ord(b)
    return result == 0


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        log(fmt % args)

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict | None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    def do_GET(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path in ("/health", "/v1/health"):
            if not _authorized(self) and path == "/v1/health":
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            # /health is local-only without requiring secret for launchd probes
            if path == "/health" and not _client_is_local(self) and not ALLOW_REMOTE:
                self._send_json(403, {"ok": False, "error": "forbidden"})
                return
            if path == "/health" and not _client_is_local(self):
                if not _authorized(self):
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
            self._send_json(200, health_payload())
            return

        if path.startswith("/v1/supplier-lookup/jobs/"):
            if not _authorized(self):
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            job_id = path.rsplit("/", 1)[-1]
            self._send_json(200, get_supplier_job(job_id))
            return

        self._send_json(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if not _authorized(self):
            self._send_json(401, {"ok": False, "error": "unauthorized"})
            return

        payload = self._read_json_body()
        if payload is None:
            self._send_json(400, {"ok": False, "error": "invalid json"})
            return

        if path in ("/v1/supplier-lookup/jobs", "/v1/supplier-lookup/job"):
            job_id = str(payload.get("job_id") or "")
            self._send_json(200, get_supplier_job(job_id))
            return

        if path != "/v1/supplier-lookup":
            self._send_json(404, {"ok": False, "error": "not found"})
            return

        brand = str(payload.get("brand") or "").strip().upper()
        want_async = _truthy(payload.get("async")) or brand in ASYNC_BRANDS
        # Explicit sync=1 forces blocking (tests / offline brands).
        if _truthy(payload.get("sync")):
            want_async = False

        try:
            if want_async:
                result = start_supplier_job(
                    query=str(payload.get("query") or ""),
                    brand=payload.get("brand"),
                    sku=str(payload.get("sku") or ""),
                    qty=payload.get("qty", 1),
                )
            else:
                result = lookup_supplier(
                    query=str(payload.get("query") or ""),
                    brand=payload.get("brand"),
                    sku=str(payload.get("sku") or ""),
                    qty=payload.get("qty", 1),
                )
        except Exception as exc:  # noqa: BLE001 — return safe error to Magento
            log(f"lookup error: {type(exc).__name__}: {exc}")
            self._send_json(
                500,
                {
                    "status": "needs_quote",
                    "brand": str(payload.get("brand") or "UNKNOWN"),
                    "part": str(payload.get("query") or payload.get("sku") or ""),
                    "price_rm": None,
                    "lead_time": None,
                    "source": None,
                    "notes": "Lookup error — please request quote via WhatsApp",
                    "qty": None,
                },
            )
            return

        self._send_json(200, result)


def main() -> int:
    if not SECRET:
        log("ERROR: set OPENCLAW_SUPPLIER_LOOKUP_SECRET in the environment / .env")
        return 1
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    log(f"listening on http://{HOST}:{PORT}  (POST /v1/supplier-lookup, job poll)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
