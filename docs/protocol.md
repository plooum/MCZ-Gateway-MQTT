# MCZ Maestro local protocol

What is known about the stove's local websocket, and how this gateway reads it.
Most of it comes from the reverse engineering in
[Chibald/maestrogateway](https://github.com/Chibald/maestrogateway) (GPL-3.0) and
[pvillmann/mcz-maestro-esphome](https://github.com/pvillmann/mcz-maestro-esphome) (GPL-3.0);
the corrections below come from a real stove.

## Connection

- The stove's Wi-Fi module is an access point named `MCZ-<serial>`.
  Its DHCP server gives addresses in `192.168.120.0/24`; the stove is `192.168.120.1`.
- Websocket, no TLS, no authentication: `ws://192.168.120.1:81`.
- Text frames, fields separated by `|`.

## Requests (sent by the gateway)

| Request | Effect |
| :--- | :--- |
| `C\|RecuperoInfo` | The stove answers with an info frame (`01\|...`). Sent every `poll_interval` seconds. |
| `C\|WriteParametri\|<id>\|<value>` | Writes a setting (see below). |
| `C\|Diagnostica\|<id>\|<value>` | Drives a stove part directly in diagnostics mode. **Never sent by this gateway.** |
| `C\|RecuperoParametriExtra\|11` | The stove answers with an extra-parameters frame (`03\|...`). Sent every 5 minutes and after a database write. |
| `C\|WriteBancaDati\|<cell>\|<bytes>\|<hex>` | Writes a cell of the stove's database (see below). |
| `C\|SalvaDataOra\|<ddmmyyyyHHMM>` | Sets the stove clock. Not used yet. |

## Replies

The first field is the type. Only `01` is decoded; every other type is logged and
published raw on `<base_topic>/raw/<type>` so it can be studied.

| Type | Name in the original code | Decoded |
| :--- | :--- | :--- |
| `00` | Parameters | no |
| `01` | Info | yes |
| `02` | Database | no |
| `03` | ExtraParameters | yes |
| `04` | ChronoDays | no |
| `0A` | Alarms | no |
| `0B` | WifiSonde | no |
| `0D` | DatabaseName | no |
| `0E` | SoftwareVersion | no |
| `AA` | StringData (answer to `SalvaDataOra`) | no |

Read requests seen in other projects (not all tried here): `C|RecuperoParametri` (`00`),
`C|RecuperoBancaDati|<n>` (`02`), `C|RecuperoGiornoChrono` (`04`), `C|RecuperaAllarmi` (`0A`),
`C|RecuperoSondeWiFi` (`0B`), `C|RecuperoElencoBancheDati` (`0D`), `C|RecuperoVersioneSW` (`0E`,
it contains the Wi-Fi password).

## Info frame (`01`)

60 hexadecimal fields. Their meaning is in
[`src/mcz_gateway/protocol.py`](../src/mcz_gateway/protocol.py) (`INFO_FIELDS`).
Temperatures are in half degrees (`0x2b` = 21.5 °C), except the fume
temperature, in whole degrees. Durations are in seconds.

### Differences with maestrogateway

| Topic | maestrogateway | This gateway |
| :--- | :--- | :--- |
| Absent sensors (`ff`) | published as 127.5 °C or 255 | `null` for the optional fields (puffer, boiler, NTC3, return, Wi-Fi probes, brazier...) |
| Brazier `ff` | "CLR" (cleaning needed) | `null`: the sensor is absent |
| Power on/off | "on" for extinguishing and cooling, "off" during an eco pause | the Home Assistant mode stays "heat" during an eco pause and keeps the previous mode while extinguishing or cooling |
| Unknown stove state | silently "off" | "Unknown state N", logged |
| Integer commands | sent as `3.0` | sent as `3`, range-checked |
| Untested and diagnostics commands | sendable by name | not available |
| Invalid hex field | crashes the frame handler | field set to `null` |
| Frames with more than 60 fields | extra fields named `UnknownN` | kept as `field_N` and logged |
| Websocket | reconnects every 6 minutes | one connection, reconnected when no info frame arrives for 3 polls |

`power_level` (field 29) reads 11 to 15 for power 1 to 5, but is written 1 to 5:
`C|WriteParametri|36|3` sets power 3 and field 29 then reads `0d` (checked on a real
stove, in manual and automatic mode; in automatic mode the stove may change it itself).

## Extra-parameters frame (`03`)

Answer to `C|RecuperoParametriExtra|11`, hexadecimal fields. Seen on a real stove:
`03|03|02|01|0258|01|00|ff|...`

| Index | Meaning | Database cell | Write |
| :--- | :--- | :--- | :--- |
| 0 | air recipe | 459 | not exposed |
| 1 | pellet recipe | 460 | not exposed |
| 2 | room input: 0 thermostat, 1 stove probe, 255 Wi-Fi probe | | not exposed |
| 3 | eco stop delay, seconds (`0258` = 10 min) | 148, 2 bytes | `C\|WriteBancaDati\|148\|2\|0258` |
| 4 | eco restart hysteresis, whole °C below the setpoint | 294, 1 byte | `C\|WriteBancaDati\|294\|1\|02` |

The hysteresis was checked on a real stove: written 2 then 1 from Home Assistant,
read back by the stove one second later, and shown by the MCZ app. The app offers
0 to 5 °C, step 1. Database cells are probably kept in permanent memory: write them
by hand, not from a repeating automation.

### Open questions

- `unknown_55`, `mode` (51), `active_temperature` (46): meaning unknown.
- The parameters frame (`00`): setpoint, power and fan limits per byte, not decoded yet.

## Finding new fields

The `probe` tools only read; they never send a setting.

```bash
mcz-gateway probe read                 # decode one info frame, field by field
mcz-gateway probe watch                # print every field that changes
mcz-gateway probe listen               # print every frame the stove sends, whatever its type
mcz-gateway probe listen 'C|RecuperoParametriExtra|11' 'C|RecuperoParametri' -d 10
```

`probe listen` only accepts read requests (`C|Recupero...`, optionally followed by `|<number>`). To identify a field,
run `probe watch`, change one setting on the stove's panel or in the MCZ app, and
note which field moves.
