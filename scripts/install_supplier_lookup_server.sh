#!/bin/bash
# Install / remove LaunchAgent for OpenClaw supplier-lookup HTTP API (Magento bridge P1).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/openclaw_env.sh" 2>/dev/null || true

BASE_DIR="${OPENCLAW_BASE_DIR:-/Users/evon/OpenClaw}"
PLIST_SRC="$BASE_DIR/scripts/com.openclaw.supplier-lookup.plist"
PLIST_DST="$HOME/Library/LaunchAgents/com.openclaw.supplier-lookup.plist"
LABEL="com.openclaw.supplier-lookup"
PY="$BASE_DIR/.venv/bin/python"
SERVER="$BASE_DIR/scripts/supplier_lookup_server.py"

chmod +x "$SERVER" "$BASE_DIR/scripts/install_supplier_lookup_server.sh" 2>/dev/null || true

ensure_secret() {
    local env_file="$BASE_DIR/.env"
    if [[ ! -f "$env_file" ]]; then
        touch "$env_file"
    fi
    if grep -q '^OPENCLAW_SUPPLIER_LOOKUP_SECRET=' "$env_file" 2>/dev/null; then
        return 0
    fi
    # Generate once; do not echo the value.
    local secret
    secret="$(/usr/bin/openssl rand -hex 24)"
    printf '\n# Magento supplier-lookup API (Phase 1)\nOPENCLAW_SUPPLIER_LOOKUP_SECRET=%s\nOPENCLAW_SUPPLIER_LOOKUP_HOST=127.0.0.1\nOPENCLAW_SUPPLIER_LOOKUP_PORT=9787\n' "$secret" >>"$env_file"
    echo "Wrote OPENCLAW_SUPPLIER_LOOKUP_SECRET to .env (value not printed)"
}

case "${1:-install}" in
    install|start)
        ensure_secret
        mkdir -p "$HOME/Library/LaunchAgents" "$BASE_DIR/logs"
        sed "s|__BASE_DIR__|$BASE_DIR|g; s|__HOME__|$HOME|g" "$PLIST_SRC" >"$PLIST_DST"
        launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
        launchctl bootstrap "gui/$(id -u)" "$PLIST_DST"
        launchctl enable "gui/$(id -u)/$LABEL" 2>/dev/null || true
        launchctl kickstart -k "gui/$(id -u)/$LABEL" 2>/dev/null || launchctl load "$PLIST_DST"
        echo "Installed $LABEL"
        echo "  Health:  curl -s http://127.0.0.1:9787/health"
        echo "  Log:     $BASE_DIR/logs/supplier_lookup_server.log"
        ;;
    uninstall|stop|remove)
        launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
        rm -f "$PLIST_DST"
        echo "Removed $LABEL"
        ;;
    status)
        launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | head -40 || echo "not loaded"
        ;;
    *)
        echo "Usage: $0 {install|uninstall|status}"
        exit 1
        ;;
esac
