# MCZ Maestro local protocol

What is known about the stove's local websocket, and how this gateway reads it.
Most of it comes from the reverse engineering in
[Chibald/maestrogateway](https://github.com/Chibald/maestrogateway) (GPL-3.0);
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
| `C\|SalvaDataOra\|<ddmmyyyyHHMM>` | Sets the stove clock. Not used yet. |

## Replies

The first field is the type. Only `01` is decoded; every other type is logged and
published raw on `<base_topic>/raw/<type>` so it can be studied.

| Type | Name in the original code | Decoded |
| :--- | :--- | :--- |
| `00` | Parameters | no |
| `01` | Info | yes |
| `02` | Database | no |
| `03` | ExtraParameters | no |
| `04` | ChronoDays | no |
| `0A` | Alarms | no |
| `0B` | WifiSonde | no |
| `0D` | DatabaseName | no |
| `0E` | SoftwareVersion | no |
| `AA` | StringData (answer to `SalvaDataOra`) | no |

The requests that make the stove send types other than `01` are not known yet.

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

### Open questions

- `power_level` (field 29) reads 15 on a stove running at "Power 5" in automatic
  mode, not 1 to 5. Watch it while changing the power by hand.
- `unknown_55`, `mode` (51), `active_temperature` (46): meaning unknown.
- The negative hysteresis set in the MCZ cloud app is not in the info frame.
  It is probably in a parameters frame (`00` or `03`).

## Finding new fields

The `probe` tools only read; they never send a setting.

```bash
mcz-gateway probe read                 # decode one info frame, field by field
mcz-gateway probe watch                # print every field that changes
mcz-gateway probe listen               # print every frame the stove sends, whatever its type
mcz-gateway probe listen 'C|RecuperoParametri' -d 20 -o frames.log
```

`probe listen` only accepts read requests (`C|Recupero...`). To identify a field,
run `probe watch`, change one setting on the stove's panel or in the MCZ app, and
note which field moves.
