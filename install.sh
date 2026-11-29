#!/usr/bin/env bash
# Install or update MCZ-Gateway-MQTT as a systemd service (Raspberry Pi OS, Debian, Ubuntu...).
#
#   git clone https://github.com/plooum/MCZ-Gateway-MQTT && cd MCZ-Gateway-MQTT && sudo ./install.sh
#
# Run it again after a `git pull` to update: the configuration is kept.
# Non-interactive install: sudo MQTT_HOST=192.168.1.10 MQTT_USER=mcz MQTT_PASSWORD=... ./install.sh --yes
set -euo pipefail

APP_DIR=/opt/mcz-gateway
CONF_DIR=/etc/mcz-gateway
CONF="$CONF_DIR/config.toml"
SERVICE=mcz-gateway
SERVICE_USER=mcz-gateway
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ASSUME_YES=0
SKIP_WIFI=0

usage() {
    cat <<EOF
Usage: sudo ./install.sh [--yes] [--no-wifi]
  --yes      no questions; MQTT settings come from MQTT_HOST, MQTT_PORT, MQTT_USER, MQTT_PASSWORD
  --no-wifi  do not offer to connect to the stove's Wi-Fi
EOF
}

for arg in "$@"; do
    case "$arg" in
        -y|--yes) ASSUME_YES=1 ;;
        --no-wifi) SKIP_WIFI=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; usage; exit 2 ;;
    esac
done

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
ask() { # ask <prompt> <default> -> answer on stdout
    local answer
    read -r -p "$1 [$2]: " answer </dev/tty
    printf '%s' "${answer:-$2}"
}

[[ $EUID -eq 0 ]] || { echo "Run as root: sudo ./install.sh" >&2; exit 1; }

# ------------------------------------------------------------------ packages
if command -v apt-get >/dev/null; then
    info "Installing system packages"
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv >/dev/null
fi
python3 - <<'EOF' || { echo "Python 3.11 or newer is required" >&2; exit 1; }
import sys
sys.exit(0 if sys.version_info >= (3, 11) else 1)
EOF

# ---------------------------------------------------------------- user, venv
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
    info "Creating system user $SERVICE_USER"
    useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$SERVICE_USER"
fi

info "Installing the gateway in $APP_DIR"
mkdir -p "$APP_DIR"
if [[ ! -x "$APP_DIR/venv/bin/python" ]]; then
    python3 -m venv "$APP_DIR/venv"
fi
"$APP_DIR/venv/bin/pip" install --quiet --upgrade pip
# Build from a copy: pip writes build files next to the sources, which would
# leave root-owned files in the user's clone.
BUILD_DIR="$(mktemp -d)"
trap 'rm -rf "$BUILD_DIR"' EXIT
cp -r "$SRC_DIR/pyproject.toml" "$SRC_DIR/README.md" "$SRC_DIR/src" "$BUILD_DIR/"
"$APP_DIR/venv/bin/pip" install --quiet --upgrade "$BUILD_DIR"
# Same version number after a `git pull`: reinstall the gateway itself anyway.
"$APP_DIR/venv/bin/pip" install --quiet --force-reinstall --no-deps "$BUILD_DIR"
ln -sf "$APP_DIR/venv/bin/mcz-gateway" /usr/local/bin/mcz-gateway
VERSION="$("$APP_DIR/venv/bin/mcz-gateway" --version)"
info "Installed version $VERSION"

# ---------------------------------------------------------------- stove Wi-Fi
if [[ $SKIP_WIFI -eq 0 && $ASSUME_YES -eq 0 ]] && command -v nmcli >/dev/null; then
    if ping -c1 -W2 192.168.120.1 >/dev/null 2>&1; then
        info "The stove answers on 192.168.120.1"
    else
        warn "The stove does not answer on 192.168.120.1"
        if [[ "$(ask "Connect to the stove's Wi-Fi now? (y/n)" y)" == y* ]]; then
            "$SRC_DIR/scripts/setup-stove-wifi.sh" || warn "Wi-Fi setup failed: run scripts/setup-stove-wifi.sh later"
        fi
    fi
fi

# ------------------------------------------------- Wi-Fi supervision rights
# The gateway reconnects or releases the stove's Wi-Fi through NetworkManager.
if command -v nmcli >/dev/null; then
    if [[ -d /etc/polkit-1 ]] || command -v pkcheck >/dev/null; then
        info "Allowing $SERVICE_USER to reconnect the stove's Wi-Fi (polkit)"
        install -d -m 755 /etc/polkit-1/rules.d
        install -m 644 "$SRC_DIR/scripts/50-mcz-gateway.rules" /etc/polkit-1/rules.d/50-mcz-gateway.rules
    else
        warn "polkit not found: the gateway will watch the Wi-Fi link but not repair it"
    fi
    # Wi-Fi power saving drops links on Raspberry Pi: disable it on the stove connection.
    while IFS=: read -r name kind; do
        [[ "$kind" == 802-11-wireless ]] || continue
        name="${name//\\:/:}"
        if [[ "$(nmcli -g 802-11-wireless.ssid connection show "$name" 2>/dev/null)" == MCZ* ]]; then
            nmcli connection modify "$name" 802-11-wireless.powersave 2 || true
        fi
    done < <(nmcli -t -f NAME,TYPE connection show)
fi

# ------------------------------------------------------------- configuration
mkdir -p "$CONF_DIR"
if [[ -f "$CONF" ]]; then
    info "Keeping the existing configuration $CONF"
else
    info "Creating $CONF"
    MQTT_HOST="${MQTT_HOST:-}"
    MQTT_PORT="${MQTT_PORT:-1883}"
    MQTT_USER="${MQTT_USER:-}"
    MQTT_PASSWORD="${MQTT_PASSWORD:-}"
    DEVICE_NAME="${DEVICE_NAME:-Pellet stove}"
    if [[ $ASSUME_YES -eq 0 ]]; then
        echo "MQTT broker (for Home Assistant: the host running the Mosquitto broker)."
        MQTT_HOST="$(ask "Broker address" "$MQTT_HOST")"
        MQTT_PORT="$(ask "Broker port" "$MQTT_PORT")"
        MQTT_USER="$(ask "MQTT user (empty for none)" "$MQTT_USER")"
        if [[ -n "$MQTT_USER" ]]; then
            read -r -s -p "MQTT password: " MQTT_PASSWORD </dev/tty; echo
        fi
        DEVICE_NAME="$(ask "Stove name in Home Assistant" "$DEVICE_NAME")"
    fi
    MQTT_HOST="$MQTT_HOST" MQTT_PORT="$MQTT_PORT" MQTT_USER="$MQTT_USER" MQTT_PASSWORD="$MQTT_PASSWORD" \
    DEVICE_NAME="$DEVICE_NAME" python3 - "$SRC_DIR/config.example.toml" "$CONF" <<'EOF'
import json, os, re, sys

text = open(sys.argv[1], encoding="utf-8").read()

def put(section, key, value):
    global text
    literal = json.dumps(value) if isinstance(value, str) else str(value)
    pattern = re.compile(r"(\[%s\][^\[]*?^%s = )[^\n]*" % (re.escape(section), re.escape(key)), re.M)
    text, count = pattern.subn(lambda m: m.group(1) + literal, text, count=1)
    assert count == 1, (section, key)

put("mqtt", "host", os.environ["MQTT_HOST"])
put("mqtt", "port", int(os.environ["MQTT_PORT"]))
put("mqtt", "username", os.environ["MQTT_USER"])
put("mqtt", "password", os.environ["MQTT_PASSWORD"])
put("device", "name", os.environ["DEVICE_NAME"])
fd = os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
with os.fdopen(fd, "w", encoding="utf-8") as out:
    out.write(text)
EOF
fi
chown root:"$SERVICE_USER" "$CONF_DIR" "$CONF"
chmod 750 "$CONF_DIR"
chmod 640 "$CONF"
"$APP_DIR/venv/bin/python" -c "from pathlib import Path; from mcz_gateway.config import load; load(Path('$CONF'))" \
    || { echo "Invalid configuration $CONF" >&2; exit 1; }

# ------------------------------------------------------------------- service
info "Installing the systemd service"
install -m 644 "$SRC_DIR/scripts/mcz-gateway.service" "/etc/systemd/system/$SERVICE.service"
systemctl daemon-reload
systemctl enable "$SERVICE" >/dev/null 2>&1

if grep -Eq '^host = ""' <(sed -n '/^\[mqtt\]/,/^\[/p' "$CONF"); then
    warn "No MQTT broker set: edit $CONF (sudo nano $CONF), then: sudo systemctl restart $SERVICE"
    systemctl stop "$SERVICE" 2>/dev/null || true
else
    systemctl restart "$SERVICE"
    sleep 3
    if systemctl is-active --quiet "$SERVICE"; then
        info "The gateway is running. Logs: journalctl -u $SERVICE -f"
    else
        warn "The gateway did not start: journalctl -u $SERVICE -n 50"
        exit 1
    fi
fi

cat <<EOF

Done. Useful commands:
  mcz-gateway probe read            read and decode the stove's data once
  mcz-gateway probe watch           show which values change
  journalctl -u $SERVICE -f         gateway logs
  sudo nano $CONF                   settings (then: sudo systemctl restart $SERVICE)
EOF
