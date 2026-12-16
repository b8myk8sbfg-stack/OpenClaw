#!/bin/bash
# OBM → Magento incremental catalog sync wrapper for launchd / manual runs.
# Default scheduled mode APPLIES changes. Pass --dry-run for read-only.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/openclaw_env.sh"

BASE_DIR="${OPENCLAW_BASE_DIR:-/Users/evon/OpenClaw}"
LOG_DIR="${BASE_DIR}/logs"
LOG_FILE="${LOG_DIR}/obm_magento_sync.log"
FIFO_INBOX="${OBM_FIFO_INBOX:-/Users/evon/Robo_eStore/magento/fifo_inbox}"
ORPHAN_ALLOWLIST="${OBM_ORPHAN_ALLOWLIST:-/Users/evon/Robo_eStore/magento/obm_orphan_allowlist.txt}"
REPORT_DIR="${BASE_DIR}/magento_agent/reports/obm_sync"
OBM_ENV="${BASE_DIR}/.env"
MAGENTO_ENV="${BASE_DIR}/magento_agent/.env"

mkdir -p "$LOG_DIR" "$FIFO_INBOX" "$REPORT_DIR"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] $*" | tee -a "$LOG_FILE"
}

MODE="apply"
EXTRA=()
for arg in "$@"; do
    case "$arg" in
        --dry-run|dry-run)
            MODE="dry-run"
            ;;
        *)
            EXTRA+=("$arg")
            ;;
    esac
done

log "=== OBM Magento sync start mode=${MODE} ==="

# OpenSearch required for Magento product/stock saves
if command -v docker >/dev/null 2>&1; then
    if ! docker ps --format '{{.Names}}' 2>/dev/null | grep -qx 'magento-opensearch'; then
        log "Starting magento-opensearch container…"
        docker start magento-opensearch >/dev/null 2>&1 || true
        sleep 3
    fi
fi

UV_BIN="$(resolve_uv_bin || true)"
if [[ -z "${UV_BIN}" ]]; then
    log "ERROR: uv not found on PATH"
    exit 2
fi

cd "$BASE_DIR"

CMD=(
    "$UV_BIN" run python -m magento_agent.obm_sync
    --fifo-inbox "$FIFO_INBOX"
    --orphan-allowlist "$ORPHAN_ALLOWLIST"
    --obm-env "$OBM_ENV"
    --magento-env "$MAGENTO_ENV"
    --report-dir "$REPORT_DIR"
    --workers 6
)

if [[ "$MODE" == "apply" ]]; then
    CMD+=(--apply --confirm APPLY)
fi

if ((${#EXTRA[@]})); then
    CMD+=("${EXTRA[@]}")
fi

log "Running: ${CMD[*]}"
set +e
"${CMD[@]}" >>"$LOG_FILE" 2>&1
RC=$?
set -e

log "=== OBM Magento sync end rc=${RC} ==="
exit "$RC"
