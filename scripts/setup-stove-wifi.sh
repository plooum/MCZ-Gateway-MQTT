#!/usr/bin/env bash
# Connect this machine's Wi-Fi to the stove's access point with NetworkManager,
# without ever using it as the route to the Internet.
#
#   sudo scripts/setup-stove-wifi.sh [SSID] [interface]
#
# Without an SSID, the first network named "MCZ-..." in range is used.
# The Wi-Fi key is asked for (it is printed on the stove's Wi-Fi module or manual).
set -euo pipefail

STOVE_IP=192.168.120.1
SSID="${1:-}"
IFACE="${2:-}"

[[ $EUID -eq 0 ]] || { echo "Run as root: sudo $0" >&2; exit 1; }
command -v nmcli >/dev/null || { echo "NetworkManager (nmcli) is required" >&2; exit 1; }

if [[ -z "$IFACE" ]]; then
    IFACE="$(nmcli -t -f DEVICE,TYPE device | awk -F: '$2=="wifi"{print $1; exit}')"
    [[ -n "$IFACE" ]] || { echo "No Wi-Fi interface found" >&2; exit 1; }
fi

# Raspberry Pi: the Wi-Fi stays blocked until a country is set.
if command -v raspi-config >/dev/null && [[ -z "$(raspi-config nonint get_wifi_country 2>/dev/null)" ]]; then
    read -r -p "Wi-Fi country code (e.g. FR): " country </dev/tty
    raspi-config nonint do_wifi_country "${country^^}"
fi
command -v rfkill >/dev/null && rfkill unblock wifi || true
nmcli radio wifi on

echo "Scanning on $IFACE..."
nmcli device wifi rescan ifname "$IFACE" 2>/dev/null || true
sleep 5
nmcli -f SSID,SIGNAL,CHAN device wifi list ifname "$IFACE" | grep -E '^(SSID|MCZ)' || true

if [[ -z "$SSID" ]]; then
    SSID="$(nmcli -t -f SSID device wifi list ifname "$IFACE" | grep -m1 '^MCZ' || true)"
    [[ -n "$SSID" ]] || { echo "No MCZ-... network in range: give the SSID as the first argument" >&2; exit 1; }
fi
echo "Stove network: $SSID"

if ! nmcli -t -f NAME connection show | grep -qxF "$SSID"; then
    read -r -s -p "Wi-Fi key of $SSID: " key </dev/tty; echo
    nmcli connection add type wifi ifname "$IFACE" con-name "$SSID" ssid "$SSID" \
        wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$key" >/dev/null
    unset key
fi
# Never route the Internet through the stove, reconnect at boot, keep trying,
# no Wi-Fi power saving (a known cause of dropped links on Raspberry Pi).
nmcli connection modify "$SSID" ipv4.never-default yes ipv6.method disabled \
    connection.autoconnect yes connection.autoconnect-retries 0 802-11-wireless.powersave 2

# The stove's DHCP server is sometimes slow on the first try.
for attempt in 1 2 3; do
    if nmcli connection up "$SSID" >/dev/null 2>&1; then break; fi
    echo "Attempt $attempt failed, retrying..."
    sleep 5
done

if ping -c3 -W2 "$STOVE_IP" >/dev/null; then
    echo "OK: the stove answers on $STOVE_IP"
    ip -4 -br addr show "$IFACE"
    ip route | grep '^default' || true
else
    echo "The stove does not answer on $STOVE_IP" >&2
    exit 1
fi
