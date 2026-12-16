#!/bin/bash
# Install or remove the nightly OBM→Magento catalog sync LaunchAgent.
set -euo pipefail

BASE_DIR="/Users/evon/OpenClaw"
PLIST_SRC="$BASE_DIR/scripts/com.openclaw.obm-magento-sync.plist"
PLIST_DST="$HOME/Library/LaunchAgents/com.openclaw.obm-magento-sync.plist"
SYNC_SCRIPT="$BASE_DIR/scripts/obm_magento_sync.sh"
FIFO_INBOX="/Users/evon/Robo_eStore/magento/fifo_inbox"
LABEL="com.openclaw.obm-magento-sync"

chmod +x "$SYNC_SCRIPT" "$BASE_DIR/scripts/install_obm_magento_sync.sh"

case "${1:-install}" in
    install)
        mkdir -p "$HOME/Library/LaunchAgents" "$BASE_DIR/logs" "$FIFO_INBOX"
        # Seed inbox with newest Stock FIFO CSV from magento/ if inbox empty
        if [[ -z "$(ls -A "$FIFO_INBOX"/*.csv 2>/dev/null || true)" ]]; then
            newest="$(ls -t /Users/evon/Robo_eStore/magento/*.csv 2>/dev/null | head -1 || true)"
            if [[ -n "$newest" ]]; then
                cp "$newest" "$FIFO_INBOX/"
                echo "Seeded FIFO inbox with $(basename "$newest")"
            fi
        fi
        cp "$PLIST_SRC" "$PLIST_DST"
        launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || \
            launchctl unload "$PLIST_DST" 2>/dev/null || true
        launchctl bootstrap "gui/$(id -u)" "$PLIST_DST" 2>/dev/null || \
            launchctl load "$PLIST_DST"
        echo "Installed: $LABEL"
        echo "  Schedule: nightly 02:30 Asia/Singapore (machine local)"
        echo "  Script:   $SYNC_SCRIPT"
        echo "  FIFO drop folder: $FIFO_INBOX"
        echo "  Log:      $BASE_DIR/logs/obm_magento_sync.log"
        echo "  Manual dry-run: $SYNC_SCRIPT --dry-run"
        echo "  Manual apply:   $SYNC_SCRIPT"
        launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | head -40 || \
            launchctl list | grep obm-magento || true
        ;;
    uninstall)
        launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || \
            launchctl unload "$PLIST_DST" 2>/dev/null || true
        rm -f "$PLIST_DST"
        echo "Removed $LABEL"
        ;;
    run-dry)
        bash "$SYNC_SCRIPT" --dry-run
        ;;
    run-apply)
        bash "$SYNC_SCRIPT"
        ;;
    status)
        launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null || \
            echo "Not loaded: $LABEL"
        ;;
    *)
        echo "Usage: $0 [install|uninstall|run-dry|run-apply|status]"
        exit 1
        ;;
esac
