#!/bin/bash
# Copy Robomatics_SupplierBridge from OpenClaw into the live Magento tree and enable it.
set -euo pipefail

BASE_DIR="${OPENCLAW_BASE_DIR:-/Users/evon/OpenClaw}"
SRC="$BASE_DIR/magento_agent/supplier_bridge_module/Robomatics/SupplierBridge"
MAGENTO_ROOT="${MAGENTO_ROOT:-/Users/evon/Robo_eStore/magento}"
DST="$MAGENTO_ROOT/app/code/Robomatics/SupplierBridge"
PHP_BIN="${PHP_BIN:-php}"

if [[ ! -d "$SRC" ]]; then
    echo "Missing module source: $SRC" >&2
    exit 1
fi
if [[ ! -f "$MAGENTO_ROOT/bin/magento" ]]; then
    echo "Magento root not found: $MAGENTO_ROOT" >&2
    exit 1
fi

mkdir -p "$(dirname "$DST")"
rsync -a --delete "$SRC/" "$DST/"
echo "Synced module → $DST"

cd "$MAGENTO_ROOT"
"$PHP_BIN" bin/magento module:enable Robomatics_SupplierBridge
"$PHP_BIN" bin/magento setup:upgrade --keep-generated
# Production store needs compile + static for new frontend assets
if "$PHP_BIN" bin/magento deploy:mode:show 2>/dev/null | grep -qi production; then
    "$PHP_BIN" -d memory_limit=2G bin/magento setup:di:compile
    "$PHP_BIN" -d memory_limit=2G bin/magento setup:static-content:deploy -f en_US
fi
"$PHP_BIN" bin/magento cache:flush

echo "Robomatics_SupplierBridge deployed."
echo "Set shared secret (value not echoed here):"
echo "  php bin/magento config:set --lock-env robomatics_supplier_bridge/general/api_secret 'YOUR_SECRET'"
echo "  php bin/magento cache:flush"
