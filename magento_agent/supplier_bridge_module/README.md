# Robomatics_SupplierBridge (Magento P1)

Empty-search / zero-price PDP CTA → OpenClaw `POST /v1/supplier-lookup` → indicative quote + WhatsApp.

## Deploy

```bash
/Users/evon/OpenClaw/scripts/deploy_supplier_bridge_magento.sh
```

Set `robomatics_supplier_bridge/general/api_secret` to match OpenClaw env `OPENCLAW_SUPPLIER_LOOKUP_SECRET` (never commit the value).

## Locked behaviour

- Explicit **Check suppliers** only (no auto-lookup on empty search)
- Brand chip required for SMC / Parker / Burkert / Markem
- No Add to cart from supplier results
- No Magento SKU create for supplier-only parts

## Indicative pricing (viewer-aware)

OpenClaw returns raw `cost_rm`. Magento chooses `price_rm` for the storefront session; WhatsApp prefills that same `price_rm`.

| Viewer | Price |
|--------|--------|
| Guest (not logged in) | `cost_rm / markup_divisor` (default **0.6**) — e.g. AS4000-04-H `57.69` → **96.15** |
| Staff allowlist | raw `cost_rm` — e.g. **57.69** |
| Other logged-in customers | Same customer-group divisors as OBM Magento sync (END USER 0.7, Retailer 0.75, Wholesale 0.8, RoboCEO 1.0). General / unknown → guest markup. No active Magento catalog price rules on this store (verified Dec 2026). |

### Staff allowlist

Config: `robomatics_supplier_bridge/general/staff_cost_allowlist` (empty by default).

Optional env override (no code change): `ROBOMATICS_SUPPLIER_BRIDGE_STAFF_ALLOWLIST`.

Each comma-separated entry is an exact storefront account written as `<customer_id>:<email>`, for example `4:stephen@robomatics.sg`. Both the customer ID and the login email must match, so a new registrant cannot qualify by choosing a staff name.

Add future staff in Admin → Robomatics → Supplier Bridge without deploying code.

`cost_rm` and `markup_divisor` are only returned to viewers whose price equals cost. Everyone else receives the marked-up `price_rm` alone.

## SMC wait / poll (production)

Magento **production** serves `pub/static` assets. After changing frontend JS/CSS, run `scripts/deploy_supplier_bridge_magento.sh` so static files are republished. Stale static JS treats `in_progress` as a finished quote and paints **TBC** next to the wait copy.

- Lookup URL is path-only / same-origin (`www` and apex both work through Cloudflare). Never poll `127.0.0.1`.
- While `in_progress`, hide the quote card (no TBC). Poll up to **300s**. Retry transient poll failures.
- Job / service failure shows a clear error, not a silent TBC card.
- Guest SMC `AS4000-04-H` → **96.15**; staff allowlist → **57.69**.
- Current cache-bust widget: `supplier-check.js` + `supplier-lookup.css`. Search CTA renders **above** results when there is no exact catalog match.
- Do not set a jQuery-readable `data-*` flag before the widget binds; jQuery `.data()` will treat it as already initialized and chips stay inert.
