# Robomatics_SupplierBridge (Magento P1)

Empty-search / zero-price PDP CTA → OpenClaw `POST /v1/supplier-lookup` → indicative quote + WhatsApp.

## Deploy

```bash
/Users/evon/OpenClaw/scripts/deploy_supplier_bridge_magento.sh
```

Set `robomatics_supplier_bridge/general/api_secret` to match OpenClaw env `OPENCLAW_SUPPLIER_LOOKUP_SECRET` (never commit the value).

## Locked behaviour

- Explicit **Check suppliers** only (no auto-lookup on empty search)
- Brand chip required for SMC / Parker / Burkert
- No Add to cart from supplier results
- No Magento SKU create for supplier-only parts


## Markup

OpenClaw returns raw `cost_rm`. Magento applies `robomatics_supplier_bridge/general/markup_divisor` (default 0.6):

`price_rm = cost_rm / 0.6`  (e.g. AS4000-04: 37.89 → 63.15)
