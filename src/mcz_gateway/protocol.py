"""MCZ Maestro websocket protocol: frame decoding and command encoding.

The stove listens on ws://192.168.120.1:81 on its own Wi-Fi access point.
Messages are text frames made of fields separated by "|":

* requests start with "C|", e.g. "C|RecuperoInfo" (read the info frame);
* replies start with a two-character type, e.g. "01|..." for the info frame,
  followed by hexadecimal fields.

Field meanings come from the reverse engineering done in
https://github.com/Chibald/maestrogateway (GPL-3.0), corrected where a real
stove showed otherwise (see docs/protocol.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

READ_INFO = "C|RecuperoInfo"
# Extra parameters (reply "03|..."): recipes, room probe, eco stop delay and hysteresis.
READ_EXTRA = "C|RecuperoParametriExtra|11"

# Only requests whose name starts with "Recupero" ("retrieve") are allowed by the
# probe: they read data and never change a setting.
READ_REQUEST_RE = re.compile(r"^C\|Recupero[A-Za-z]+(\|[0-9]{1,3})?$")

MESSAGE_TYPES = {
    "00": "parameters",
    "01": "info",
    "02": "database",
    "03": "extra_parameters",
    "04": "chrono_days",
    "0A": "alarms",
    "0B": "wifi_sonde",
    "0D": "database_name",
    "0E": "software_version",
    "AA": "string_data",
}


@dataclass(frozen=True)
class Field:
    index: int
    key: str
    kind: str = "int"  # int, temperature, hours, bool, firmware, threeway
    # A sensor or feature the stove may not have: an all-"f" value means "absent".
    optional: bool = False


# Info frame ("01|..."): field index -> meaning.
INFO_FIELDS: tuple[Field, ...] = (
    Field(1, "stove_state"),
    Field(2, "front_fan"),
    Field(3, "ducted_fan_1"),
    Field(4, "ducted_fan_2"),
    Field(5, "fume_temperature"),  # whole degrees, not halves
    Field(6, "ambient_temperature", "temperature"),
    Field(7, "puffer_temperature", "temperature", optional=True),
    Field(8, "boiler_temperature", "temperature", optional=True),
    Field(9, "ntc3_temperature", "temperature", optional=True),
    Field(10, "candle_condition"),
    Field(11, "active_set"),
    Field(12, "fume_fan_rpm"),
    Field(13, "worm_wheel_rpm_set"),
    Field(14, "worm_wheel_rpm_live"),
    Field(15, "three_way_valve", "threeway", optional=True),
    Field(16, "pump_pwm"),
    Field(17, "brazier", optional=True),
    Field(18, "profile"),
    Field(19, "modbus_address"),
    Field(20, "active_mode", "bool"),
    Field(21, "active_live"),
    Field(22, "control_mode", "bool"),  # 1 = automatic power, 0 = manual
    Field(23, "eco_mode", "bool"),
    Field(24, "silent_mode", "bool"),
    Field(25, "chronostat", "bool"),
    Field(26, "target_temperature", "temperature"),
    Field(27, "boiler_target_temperature", "temperature", optional=True),
    Field(28, "motherboard_temperature", "temperature"),
    Field(29, "power_level", "power_level"),  # read as 11..15 for power 1..5
    Field(30, "firmware_version", "firmware"),
    Field(31, "database_id"),
    Field(32, "clock_hours"),
    Field(33, "clock_minutes"),
    Field(34, "clock_day"),
    Field(35, "clock_month"),
    Field(36, "clock_year"),
    Field(37, "total_operating_hours", "hours"),
    Field(38, "hours_in_power_1", "hours"),
    Field(39, "hours_in_power_2", "hours"),
    Field(40, "hours_in_power_3", "hours"),
    Field(41, "hours_in_power_4", "hours"),
    Field(42, "hours_in_power_5", "hours"),
    Field(43, "hours_to_service"),
    Field(44, "minutes_to_switch_off"),
    Field(45, "ignitions"),
    Field(46, "active_temperature"),
    Field(47, "pellet_sensor", "bool"),
    Field(48, "fahrenheit", "bool"),
    Field(49, "sound_effects", "bool"),
    Field(50, "sleep", "bool"),
    Field(51, "mode"),
    Field(52, "wifi_sonde_temperature_1", optional=True),
    Field(53, "wifi_sonde_temperature_2", optional=True),
    Field(54, "wifi_sonde_temperature_3", optional=True),
    Field(55, "unknown_55", optional=True),
    Field(56, "set_puffer", optional=True),
    Field(57, "set_boiler", optional=True),
    Field(58, "set_health", optional=True),
    Field(59, "return_temperature", "temperature", optional=True),
    Field(60, "antifreeze", "bool"),
)
INFO_FIELDS_BY_INDEX = {f.index: f for f in INFO_FIELDS}


@dataclass(frozen=True)
class StoveState:
    text: str
    # "off": stopped; "heat": the user wants it running (even while it pauses);
    # "error": alarm; "diagnostics": service mode.
    mode: str
    # Home Assistant hvac_action: off, preheating, heating, idle.
    action: str


STOVE_STATES: dict[int, StoveState] = {
    0: StoveState("Off", "off", "off"),
    1: StoveState("Checking hot or cold", "heat", "preheating"),
    2: StoveState("Cleaning cold", "heat", "preheating"),
    3: StoveState("Loading pellets cold", "heat", "preheating"),
    4: StoveState("Start 1 cold", "heat", "preheating"),
    5: StoveState("Start 2 cold", "heat", "preheating"),
    6: StoveState("Cleaning hot", "heat", "preheating"),
    7: StoveState("Loading pellets hot", "heat", "preheating"),
    8: StoveState("Start 1 hot", "heat", "preheating"),
    9: StoveState("Start 2 hot", "heat", "preheating"),
    10: StoveState("Stabilising", "heat", "preheating"),
    11: StoveState("Power 1", "heat", "heating"),
    12: StoveState("Power 2", "heat", "heating"),
    13: StoveState("Power 3", "heat", "heating"),
    14: StoveState("Power 4", "heat", "heating"),
    15: StoveState("Power 5", "heat", "heating"),
    30: StoveState("Diagnostics", "diagnostics", "off"),
    31: StoveState("On", "heat", "heating"),
    # Extinguishing and cooling happen both after "off" and before an eco pause:
    # they keep the user's mode (see derive_mode).
    40: StoveState("Extinguishing", "keep", "idle"),
    41: StoveState("Cooling", "keep", "idle"),
    # Periodic brazier cleaning while burning (seen with a 230 °C fume temperature).
    42: StoveState("Cleaning low", "heat", "heating"),
    43: StoveState("Cleaning high", "heat", "heating"),
    44: StoveState("Unlocking screw", "heat", "idle"),
    45: StoveState("Auto eco", "heat", "idle"),
    46: StoveState("Standby", "heat", "idle"),
    48: StoveState("Diagnostics", "diagnostics", "off"),
    49: StoveState("Loading auger", "heat", "preheating"),
    50: StoveState("Error A01 - ignition failed", "error", "off"),
    51: StoveState("Error A02 - no flame", "error", "off"),
    52: StoveState("Error A03 - tank overheating", "error", "off"),
    53: StoveState("Error A04 - flue gas temperature too high", "error", "off"),
    54: StoveState("Error A05 - duct obstruction or wind", "error", "off"),
    55: StoveState("Error A06 - bad draught", "error", "off"),
    56: StoveState("Error A09 - smoke probe", "error", "off"),
    57: StoveState("Error A11 - gear motor", "error", "off"),
    58: StoveState("Error A13 - motherboard temperature", "error", "off"),
    59: StoveState("Error A14 - Active sensor fault", "error", "off"),
    60: StoveState("Error A18 - water temperature alarm", "error", "off"),
    61: StoveState("Error A19 - faulty water probe", "error", "off"),
    62: StoveState("Error A20 - auxiliary probe failure", "error", "off"),
    63: StoveState("Error A21 - pressure switch alarm", "error", "off"),
    64: StoveState("Error A22 - room probe fault", "error", "off"),
    65: StoveState("Error A23 - brazier closing fault", "error", "off"),
    66: StoveState("Error A12 - gear motor controller failure", "error", "off"),
    67: StoveState("Error A17 - endless screw jam", "error", "off"),
    69: StoveState("Waiting for security alarms", "error", "off"),
}


def _is_absent(raw: str) -> bool:
    return len(raw) > 0 and set(raw.lower()) == {"f"}


def decode_value(field: Field, raw: str) -> Any:
    if field.optional and _is_absent(raw):
        return None
    value = int(raw, 16)
    if field.kind == "temperature":
        return value / 2
    if field.kind == "hours":
        return round(value / 3600, 2)
    if field.kind == "bool":
        return bool(value)
    if field.kind == "threeway":
        return "sanitary" if value == 1 else "heating"
    if field.kind == "power_level":
        return value - 10 if 11 <= value <= 15 else value
    if field.kind == "firmware":
        # 0x010a0b -> "1.10.11"
        return ".".join(str(int(raw[i : i + 2], 16)) for i in range(0, len(raw), 2))
    return value


def split_message(message: str) -> tuple[str, list[str]]:
    parts = message.strip().split("|")
    return parts[0].upper(), parts[1:]


def decode_info(message: str, previous_mode: str | None = None) -> dict[str, Any]:
    """Decode an info frame ("01|...") into a flat dict.

    Unknown extra fields are kept as "field_<index>". A field that is not valid
    hexadecimal becomes None instead of breaking the whole frame.
    """
    msg_type, fields = split_message(message)
    if msg_type != "01":
        raise ValueError(f"not an info frame: type {msg_type!r}")
    data: dict[str, Any] = {}
    for index, raw in enumerate(fields, start=1):
        field = INFO_FIELDS_BY_INDEX.get(index, Field(index, f"field_{index}"))
        try:
            data[field.key] = decode_value(field, raw)
        except ValueError:
            data[field.key] = None
    data["field_count"] = len(fields)
    state_id = data.get("stove_state")
    state = STOVE_STATES.get(state_id) if isinstance(state_id, int) else None
    data["stove_state_text"] = state.text if state else f"Unknown state {state_id}"
    data["hvac_action"] = state.action if state else "off"
    data["hvac_mode"] = derive_mode(state, previous_mode)
    data["power"] = data["hvac_mode"] == "heat"
    data["error"] = state.text if state and state.mode == "error" else None
    data["diagnostics"] = bool(state and state.mode == "diagnostics")
    return data


# Extra parameters frame ("03|..."), 0-based index after the type. Field meanings
# from pvillmann/mcz-maestro-esphome, checked on a real stove (2026-11-28):
# "03|03|02|01|0258|01|..." with a 1 °C hysteresis and a 10 min delay in the MCZ app.
EXTRA_FIELDS = {
    0: "air_recipe",
    1: "pellet_recipe",
    2: "room_input",  # 0 = external thermostat, 1 = stove probe, 255 = Wi-Fi probe
    3: "eco_stop_delay",  # seconds on the wire, minutes here
    4: "eco_stop_hysteresis",  # whole °C below the setpoint that restarts the stove
}


def decode_extra(message: str) -> dict[str, Any]:
    """Decode an extra-parameters frame ("03|...")."""
    msg_type, fields = split_message(message)
    if msg_type != "03":
        raise ValueError(f"not an extra-parameters frame: type {msg_type!r}")
    data: dict[str, Any] = {}
    for index, key in EXTRA_FIELDS.items():
        if index >= len(fields):
            continue
        try:
            value = int(fields[index], 16)
        except ValueError:
            continue
        data[key] = round(value / 60) if key == "eco_stop_delay" else value
    return data


def derive_mode(state: StoveState | None, previous_mode: str | None) -> str:
    """Home Assistant hvac_mode ("heat" or "off") for a stove state."""
    if state is None:
        return previous_mode or "off"
    if state.mode == "keep":
        return previous_mode or "off"
    return "heat" if state.mode == "heat" else "off"


# ---------------------------------------------------------------- commands


@dataclass(frozen=True)
class Command:
    param_id: int
    kind: str  # power, temperature, bool, int
    minimum: float | None = None
    maximum: float | None = None


# Settings written with "C|WriteParametri|<id>|<value>". Only commands known to
# work on real stoves are listed; diagnostics commands are deliberately absent.
COMMANDS: dict[str, Command] = {
    "power": Command(34, "power"),
    "target_temperature": Command(42, "temperature", 5, 40),
    "eco_mode": Command(41, "bool"),
    "control_mode": Command(40, "bool"),
    "chronostat": Command(1111, "bool"),
    "silent_mode": Command(45, "bool"),
    "sound_effects": Command(50, "bool"),
    "active_mode": Command(35, "bool"),
    "power_level": Command(36, "power_level", 1, 5),
    "front_fan": Command(37, "int", 0, 6),
    "ducted_fan_1": Command(38, "int", 0, 6),
    "ducted_fan_2": Command(39, "int", 0, 6),
}



@dataclass(frozen=True)
class DatabaseCommand:
    """A setting stored in the stove's database: "C|WriteBancaDati|<cell>|<bytes>|<hex>".

    It is probably kept in permanent memory: meant for occasional changes by
    hand, not for an automation that writes it over and over.
    """

    cell: int
    size: int  # bytes, 1 or 2
    minimum: int
    maximum: int
    scale: int = 1  # wire value = value * scale


DATABASE_COMMANDS: dict[str, DatabaseCommand] = {
    # The MCZ app offers 0 to 5 °C, step 1.
    "eco_stop_hysteresis": DatabaseCommand(294, 1, 0, 5),
    # Minutes at the setpoint before an eco stop, stored in seconds.
    "eco_stop_delay": DatabaseCommand(148, 2, 1, 30, scale=60),
}

_TRUE = {"1", "on", "true", "yes", "heat"}
_FALSE = {"0", "off", "false", "no"}


def parse_bool(payload: str) -> bool:
    value = payload.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"not a boolean: {payload!r}")


def encode_command(name: str, payload: str) -> str:
    """Build the websocket message for a command, or raise ValueError."""
    database = DATABASE_COMMANDS.get(name)
    if database is not None:
        return _encode_database(name, database, payload)
    command = COMMANDS.get(name)
    if command is None:
        raise ValueError(f"unknown command {name!r}")
    if command.kind == "power":
        # The stove switches on with 1 and off with 40.
        value = 1 if parse_bool(payload) else 40
    elif command.kind == "bool":
        value = 1 if parse_bool(payload) else 0
    elif command.kind == "temperature":
        degrees = float(payload)
        if degrees * 2 != int(degrees * 2):
            raise ValueError(f"temperature must be a multiple of 0.5: {payload!r}")
        _check_range(name, command, degrees)
        value = int(degrees * 2)
    elif command.kind == "power_level":
        # Written 1..5 although the info frame reports it as 11..15
        # (checked on a real stove: writing 3 made field 29 read 0x0d).
        value = _parse_int(name, payload)
        _check_range(name, command, value)
    else:
        number = float(payload)
        if number != int(number):
            raise ValueError(f"{name} must be an integer: {payload!r}")
        _check_range(name, command, number)
        value = int(number)
    return f"C|WriteParametri|{command.param_id}|{value}"


def _parse_int(name: str, payload: str) -> int:
    number = float(payload)
    if number != int(number):
        raise ValueError(f"{name} must be an integer: {payload!r}")
    return int(number)


def _encode_database(name: str, command: DatabaseCommand, payload: str) -> str:
    value = _parse_int(name, payload)
    if not command.minimum <= value <= command.maximum:
        raise ValueError(f"{name} must be between {command.minimum} and {command.maximum}: {value}")
    raw = value * command.scale
    return f"C|WriteBancaDati|{command.cell}|{command.size}|{raw:0{command.size * 2}x}"


def _check_range(name: str, command: Command, value: float) -> None:
    if command.minimum is not None and value < command.minimum:
        raise ValueError(f"{name} below {command.minimum}: {value}")
    if command.maximum is not None and value > command.maximum:
        raise ValueError(f"{name} above {command.maximum}: {value}")
