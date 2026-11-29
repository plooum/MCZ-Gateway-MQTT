#!/usr/bin/env bash
# Remove MCZ-Gateway-MQTT. The configuration and the stove Wi-Fi connection are kept
# unless --purge is given.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "Run as root: sudo ./uninstall.sh [--purge]" >&2; exit 1; }

systemctl disable --now mcz-gateway 2>/dev/null || true
rm -f /etc/systemd/system/mcz-gateway.service /usr/local/bin/mcz-gateway \
    /etc/polkit-1/rules.d/50-mcz-gateway.rules
systemctl daemon-reload
rm -rf /opt/mcz-gateway
echo "Gateway removed."

if [[ "${1:-}" == "--purge" ]]; then
    rm -rf /etc/mcz-gateway
    userdel mcz-gateway 2>/dev/null || true
    echo "Configuration and service user removed."
    echo "The stove Wi-Fi connection is still there: nmcli connection delete <MCZ-...>"
else
    echo "Configuration kept in /etc/mcz-gateway (remove it with --purge)."
fi
echo "Home Assistant keeps the retained discovery messages: delete the device in"
echo "Settings > Devices > MQTT if you do not reinstall."
