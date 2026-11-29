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

> [!WARNING]
> Unofficial software, provided without warranty: the author is not responsible for
> the use made of it. Read the [disclaimer](#disclaimer).

## What you get in Home Assistant

One device with:

- a **thermostat** (climate): current and target temperature, on/off, `eco` preset,
  heating / preheating / idle activity;
- **switches**: power, eco mode, automatic mode, chronostat, silent mode, sound effects;
- **power level** (1 to 5);
- **settings**: eco restart hysteresis (°C below the setpoint that relights the stove after an eco stop) and eco stop delay;
- **sensors**: ambient, fume and motherboard temperatures, state, error,
  fans, operating hours, hours to service, ignitions;
- the **Wi-Fi link** to the stove: connected or not, signal, link state, and
  controls to release it or let the gateway repair it (see [Wi-Fi link](#wi-fi-link)).

The gateway only sends commands known to be safe. Diagnostics commands (which
drive the auger, igniter or fans directly) are never sent.

## Requirements

- A Linux machine with **Ethernet and Wi-Fi** (a Raspberry Pi 3B or newer is plenty),
  within Wi-Fi range of the stove. Raspberry Pi OS Lite 64-bit is recommended.
- NetworkManager (default on Raspberry Pi OS) to join the stove's Wi-Fi.
- Python 3.11 or newer (systemd mode), or Docker with the Compose plugin (Docker mode).
- An MQTT broker, e.g. the Mosquitto add-on of Home Assistant, and the MQTT integration in Home Assistant.
- The stove's Wi-Fi name (`MCZ-…`) and key, printed on its Wi-Fi module or in its manual.

## Installation

There are **two ways to run the gateway**. Both read the same configuration file and
behave the same way; pick one.

| | **systemd service** (recommended on a Raspberry Pi) | **Docker container** |
| :--- | :--- | :--- |
| For | a small dedicated machine such as a Raspberry Pi | a machine that already runs Docker |
| Footprint | about 30 MB of RAM, nothing else to install | Docker itself plus an image of about 200 MB |
| Installed by | `sudo ./install.sh` | `docker compose up -d --build` |
| Configuration | `/etc/mcz-gateway/config.toml` | `config.toml` next to `compose.yaml` |
| Logs | `journalctl -u mcz-gateway -f` | `docker logs -f mcz-gateway` |
| Read the stove | `mcz-gateway probe read` | `docker compose run --rm mcz-gateway probe read` |

In both cases the **machine itself** must be connected to the stove's Wi-Fi
(`sudo scripts/setup-stove-wifi.sh`, see below): the container uses the host's network.

### Mode 1: systemd service

The lightest mode, recommended on a Raspberry Pi. On the Pi (connected to your
network by Ethernet):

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

Update (the configuration is kept):

```bash
cd MCZ-Gateway-MQTT && git pull && sudo ./install.sh
```

Uninstall:

```bash
sudo ./uninstall.sh            # keeps /etc/mcz-gateway
sudo ./uninstall.sh --purge    # also removes the configuration and the service user
```

### Mode 2: Docker container

For a machine that already runs Docker (with the Compose plugin) and has Wi-Fi in
range of the stove.

```bash
git clone https://github.com/plooum/MCZ-Gateway-MQTT
cd MCZ-Gateway-MQTT
sudo scripts/setup-stove-wifi.sh          # connect the host to the stove's Wi-Fi
cp config.example.toml config.toml        # then set the [mqtt] section
sudo chown 10001 config.toml && sudo chmod 600 config.toml   # readable by the container user only
docker compose up -d --build
```

The container runs as an unprivileged user (uid 10001), with the host's network
(`network_mode: host`) and `restart: unless-stopped`; see [compose.yaml](compose.yaml).

Update:

```bash
git pull && docker compose up -d --build
```

Uninstall: `docker compose down`, then delete the folder.

## Configuration

See [config.example.toml](config.example.toml). Restart after a change:
`sudo systemctl restart mcz-gateway` (systemd) or `docker compose restart` (Docker).

## MQTT topics

With the default `base_topic = "mcz_gateway"`:

| Topic | Content |
| :--- | :--- |
| `mcz_gateway/status` | `online` / `offline` (gateway, retained, last will) |
| `mcz_gateway/stove` | `online` / `offline` (websocket link to the stove, retained) |
| `mcz_gateway/state` | JSON with every decoded value (retained) |
| `mcz_gateway/wifi` | JSON with the Wi-Fi link state (retained) |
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

| `wifi_link` | `ON` (keep connected) / `OFF` (release the stove's Wi-Fi) |
| `wifi_auto_reconnect` | `ON` / `OFF` |
| `wifi_reconnect` | `PRESS` |

Stove commands are ignored while the stove is not connected; Wi-Fi commands are not.

`eco_stop_hysteresis` and `eco_stop_delay` are stored in the stove's memory:
change them by hand now and then, not from an automation that writes them over and over.

## Wi-Fi link

The gateway checks the Wi-Fi link to the stove every 15 seconds and publishes it on
`mcz_gateway/wifi`. These entities stay available while the stove is not, so a
lost link shows up in Home Assistant:

| Entity | Content |
| :--- | :--- |
| **Stove Wi-Fi** | connected or not to the stove's access point (attributes: interface, connection, last repair...) |
| **Wi-Fi signal** | signal level in dBm |
| **Stove link** | `ok`, `released`, `wifi_down` (not associated: stove switched off at the mains or out of range), `stove_unreachable` (associated, the stove does not answer), `websocket_down` (the stove answers, its websocket does not) |
| **Wi-Fi repairs** | how many times the gateway repaired the link |
| **Stove Wi-Fi link** (switch) | off releases the stove's Wi-Fi: the gateway disconnects and stops talking to the stove until it is switched on again |
| **Wi-Fi auto-reconnect** (switch) | on: the gateway repairs a lost link by itself; off: neither the gateway nor NetworkManager reconnect it |
| **Reconnect Wi-Fi** (button) | connects now, even when released or with auto-reconnect off |

When auto-reconnect is on and the link has been down for 60 seconds, the gateway
activates the connection again; if that does not help, it disconnects the interface
first, then switches the Wi-Fi radio off and on. The delay between attempts grows
up to 5 minutes, in case the stove is simply switched off. It never reboots the machine.

Both choices are kept in the broker and applied again after a restart; nothing is
written in the NetworkManager connection itself. Settings: `[wifi]` in
[config.example.toml](config.example.toml).

The switches and the button need NetworkManager and the polkit rule that
`install.sh` installs ([scripts/50-mcz-gateway.rules](scripts/50-mcz-gateway.rules):
the service user may activate and disconnect network connections and switch the
Wi-Fi radio). In Docker mode, the gateway only monitors the link.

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
- `Wi-Fi ...: monitoring only` in the logs: the polkit rule is missing (run `sudo ./install.sh` again)
  or no NetworkManager connection to an `MCZ-...` network was found (set `[wifi] connection`).
- Only one client at a time may be supported by some stoves: close the MCZ app if
  the gateway keeps reconnecting.

## Credits

This gateway exists thanks to the reverse engineering shared by two projects:

- [Chibald/maestrogateway](https://github.com/Chibald/maestrogateway) (GPL-3.0): the
  stove's local websocket, the info frame fields, the stove states and the commands.
- [pvillmann/mcz-maestro-esphome](https://github.com/pvillmann/mcz-maestro-esphome)
  (GPL-3.0): the extra-parameters frame and the stove database writes, used here
  for the eco restart hysteresis and the eco stop delay.

AI-assisted.

## Disclaimer

This software is provided "as is", without warranty of any kind, as stated in the
[GPL-3.0](LICENSE) (sections 15 and 16). It is not affiliated with, endorsed by or
supported by MCZ. The protocol it uses is not documented by MCZ and may differ
between models and firmware versions.

**The author is not responsible for the use made of this system**, nor for any
damage it may cause, directly or indirectly: to the stove, to the building, to
people or to property. You are controlling a heating appliance that burns fuel:
you alone decide how you use this gateway and take full responsibility for it.
Never leave a stove running without the safety measures required by its manual
and by the regulations where you live.

## License

[GPL-3.0-or-later](LICENSE).
