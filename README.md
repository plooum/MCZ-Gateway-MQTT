# MCZ-Gateway-MQTT

[Version française](README.fr.md)

Control an **MCZ Maestro pellet stove locally**, without the MCZ cloud: a small
service, typically on a Raspberry Pi, joins the stove's own Wi-Fi, reads it
every few seconds and relays it to an **MQTT broker**. Home Assistant finds the
stove by itself through MQTT discovery.

```
 MCZ stove  ── Wi-Fi (stove access point) ──  Raspberry Pi  ── Ethernet ──  MQTT broker ── Home Assistant
192.168.120.1        ws://…:81                 mcz-gateway                     (Mosquitto)
```

It is a rewrite of [Chibald/maestrogateway](https://github.com/Chibald/maestrogateway)
with its known issues fixed (absent sensors reported as 127.5 °C, an eco pause
shown as "off", untested commands sendable...) and read-only tools to find the
settings it does not decode yet. See [docs/protocol.md](docs/protocol.md).

## What you get in Home Assistant

One device with:

- a **thermostat** (climate): current and target temperature, on/off, `eco` preset,
  heating / preheating / idle activity;
- **switches**: power, eco mode, automatic mode, chronostat, silent mode, sound effects;
- **power level** (1 to 5);
- **settings**: eco restart hysteresis (°C below the setpoint that relights the stove after an eco stop) and eco stop delay;
- **sensors**: ambient, fume and motherboard temperatures, state, error,
  fans, operating hours, hours to service, ignitions.

The gateway only sends commands known to be safe. Diagnostics commands (which
drive the auger, igniter or fans directly) are never sent.

## Requirements

- A Linux machine with **Ethernet and Wi-Fi** (a Raspberry Pi 3B or newer is plenty),
  within Wi-Fi range of the stove. Raspberry Pi OS Lite 64-bit is recommended.
- NetworkManager (default on Raspberry Pi OS) to join the stove's Wi-Fi.
- Python 3.11 or newer.
- An MQTT broker, e.g. the Mosquitto add-on of Home Assistant, and the MQTT integration in Home Assistant.
- The stove's Wi-Fi name (`MCZ-…`) and key, printed on its Wi-Fi module or in its manual.

## Installation

On the Raspberry Pi (connected to your network by Ethernet):

```bash
sudo apt install -y git
git clone https://github.com/plooum/MCZ-Gateway-MQTT
cd MCZ-Gateway-MQTT
sudo ./install.sh
```

The script:

1. installs the gateway in `/opt/mcz-gateway` (Python virtual environment) and a
   `mcz-gateway` command;
2. offers to connect to the stove's Wi-Fi if the stove does not answer
   (`scripts/setup-stove-wifi.sh`: the Internet keeps going through Ethernet);
3. asks for the MQTT broker (address, port, user, password) and writes
   `/etc/mcz-gateway/config.toml`;
4. installs and starts the `mcz-gateway` systemd service, run by an unprivileged user.

The stove then appears in Home Assistant under **Settings › Devices & services › MQTT**.

Non-interactive install:

```bash
sudo MQTT_HOST=192.168.1.10 MQTT_USER=mcz MQTT_PASSWORD=secret ./install.sh --yes
```

### Update

```bash
cd MCZ-Gateway-MQTT && git pull && sudo ./install.sh
```

The configuration is kept.

### Uninstall

```bash
sudo ./uninstall.sh            # keeps /etc/mcz-gateway
sudo ./uninstall.sh --purge    # also removes the configuration and the service user
```

### Docker

```bash
docker build -t mcz-gateway .
docker run -d --name mcz-gateway --restart unless-stopped --network host \
  -v /etc/mcz-gateway/config.toml:/etc/mcz-gateway/config.toml:ro mcz-gateway
```

The host itself must be connected to the stove's Wi-Fi.

## Configuration

`/etc/mcz-gateway/config.toml`, see [config.example.toml](config.example.toml).
Restart after a change: `sudo systemctl restart mcz-gateway`.

## MQTT topics

With the default `base_topic = "mcz_gateway"`:

| Topic | Content |
| :--- | :--- |
| `mcz_gateway/status` | `online` / `offline` (gateway, retained, last will) |
| `mcz_gateway/stove` | `online` / `offline` (websocket link to the stove, retained) |
| `mcz_gateway/state` | JSON with every decoded value (retained) |
| `mcz_gateway/raw/<type>` | raw frames from the stove, for research (`publish_raw`) |
| `mcz_gateway/set/<command>` | commands, see below |

| Command | Payload |
| :--- | :--- |
| `power` | `ON` / `OFF` |
| `hvac_mode` | `heat` / `off` |
| `target_temperature` | 5 to 40, step 0.5 |
| `preset_mode` | `eco` / `none` |
| `eco_mode`, `control_mode` (automatic), `chronostat`, `silent_mode`, `sound_effects`, `active_mode` | `ON` / `OFF` |
| `power_level` | 1 to 5 (in automatic mode the stove may change it itself) |
| `eco_stop_hysteresis` | 0 to 5 (°C) |
| `eco_stop_delay` | 1 to 30 (minutes) |
| `front_fan`, `ducted_fan_1`, `ducted_fan_2` | 0 to 6 |

Commands are ignored while the stove is not connected.

`eco_stop_hysteresis` and `eco_stop_delay` are stored in the stove's memory:
change them by hand now and then, not from an automation that writes them over and over.

## Exploring the stove

```bash
mcz-gateway probe read      # decode one info frame, field by field
mcz-gateway probe watch     # print the fields that change: change a setting and watch
mcz-gateway probe listen    # print every frame the stove sends
```

These tools only read. Details in [docs/protocol.md](docs/protocol.md).

## Troubleshooting

- `journalctl -u mcz-gateway -f`: gateway logs.
- `ping 192.168.120.1`: is the stove reachable? If not, `sudo scripts/setup-stove-wifi.sh`.
- `ip route`: the `default` route must use Ethernet (`eth0`), not the stove's Wi-Fi.
- Only one client at a time may be supported by some stoves: close the MCZ app if
  the gateway keeps reconnecting.

## Credits and license

Protocol knowledge from [Chibald/maestrogateway](https://github.com/Chibald/maestrogateway).
This project was written by an AI (Claude, Anthropic) and reviewed by its owner.

GPL-3.0-or-later. Not affiliated with MCZ. Use at your own risk: you are
controlling a heating appliance.
