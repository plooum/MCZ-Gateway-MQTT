import pytest

from mcz_gateway.protocol import READ_REQUEST_RE, STOVE_STATES, decode_extra, decode_info, derive_mode, encode_command

# Real extra-parameters frame: hysteresis 1 °C, eco stop delay 10 min in the MCZ app.
EXTRA_FRAME = "03|03|02|01|0258|01|00|ff|ff|ff|ff|ff|ff|01|01|00|00|00|00|00|00|ff|ff|00"

# Real info frame from an MCZ stove (2026-11-28, running at power 5, eco and auto on).
FRAME = (
    "01|0f|06|06|00|00db|28|ff|00|ff|00|0690|0691|0239|0234|00|00|ff|00|0f|00|0000|01|01|00|00|2b|46|3e"
    "|0f|010a0b|0f|14|08|1c|0b|07ea|02420d2a|00b47fed|0006cdc8|000c0cd9|0016c34a|00b82c14|079a|0000|0ed2"
    "|0000|00|00|00|00|00|ff|ff|ff|ff|40|32|ff|ff|01"
)


def test_decode_real_frame():
    data = decode_info(FRAME)
    assert data["field_count"] == 60
    assert data["stove_state"] == 15
    assert data["stove_state_text"] == "Power 5"
    assert data["hvac_mode"] == "heat"
    assert data["hvac_action"] == "heating"
    assert data["power"] is True
    assert data["ambient_temperature"] == 20.0
    assert data["target_temperature"] == 21.5
    assert data["fume_temperature"] == 219
    assert data["eco_mode"] is True
    assert data["control_mode"] is True
    assert data["chronostat"] is False
    assert data["firmware_version"] == "1.10.11"
    assert (data["clock_year"], data["clock_month"], data["clock_day"]) == (2026, 11, 28)
    assert data["ignitions"] == 3794
    assert data["total_operating_hours"] == pytest.approx(10523.1, abs=0.01)
    assert data["error"] is None
    assert data["power_level"] == 5  # 0x0f = 15 on the wire


def test_decode_extra_frame():
    assert decode_extra(EXTRA_FRAME) == {
        "air_recipe": 3,
        "pellet_recipe": 2,
        "room_input": 1,
        "eco_stop_delay": 10,
        "eco_stop_hysteresis": 1,
    }


def test_read_request_filter():
    assert READ_REQUEST_RE.match("C|RecuperoParametriExtra|11")
    assert READ_REQUEST_RE.match("C|RecuperoInfo")
    assert not READ_REQUEST_RE.match("C|WriteBancaDati|294|1|01")
    assert not READ_REQUEST_RE.match("C|RecuperoInfo|1|2")


def test_absent_sensors_are_none():
    data = decode_info(FRAME)
    for key in ("puffer_temperature", "ntc3_temperature", "brazier", "return_temperature",
                "wifi_sonde_temperature_1", "unknown_55", "set_health"):
        assert data[key] is None, key
    # 0x00 is a real value, not "absent"
    assert data["boiler_temperature"] == 0


def test_extra_and_broken_fields():
    data = decode_info(FRAME + "|1a|zz")
    assert data["field_count"] == 62
    assert data["field_61"] == 26
    assert data["field_62"] is None


def test_unknown_state():
    frame = "01|63" + FRAME[5:]
    data = decode_info(frame)
    assert data["stove_state_text"] == "Unknown state 99"
    assert data["power"] is False


def test_eco_pause_keeps_mode():
    extinguishing = STOVE_STATES[40]
    assert derive_mode(extinguishing, "heat") == "heat"
    assert derive_mode(extinguishing, "off") == "off"
    assert derive_mode(STOVE_STATES[45], None) == "heat"  # auto eco pause
    assert derive_mode(STOVE_STATES[0], "heat") == "off"
    assert derive_mode(STOVE_STATES[51], "heat") == "off"  # error


def test_error_state():
    data = decode_info("01|33" + FRAME[5:])
    assert data["error"].startswith("Error A02")
    assert data["power"] is False


@pytest.mark.parametrize(
    ("name", "payload", "expected"),
    [
        ("power", "ON", "C|WriteParametri|34|1"),
        ("power", "OFF", "C|WriteParametri|34|40"),
        ("target_temperature", "21.5", "C|WriteParametri|42|43"),
        ("eco_mode", "ON", "C|WriteParametri|41|1"),
        ("control_mode", "off", "C|WriteParametri|40|0"),
        ("chronostat", "1", "C|WriteParametri|1111|1"),
        ("power_level", "3", "C|WriteParametri|36|13"),
        ("power_level", "5.0", "C|WriteParametri|36|15"),
        ("eco_stop_hysteresis", "0", "C|WriteBancaDati|294|1|00"),
        ("eco_stop_hysteresis", "3", "C|WriteBancaDati|294|1|03"),
        ("eco_stop_delay", "10", "C|WriteBancaDati|148|2|0258"),
    ],
)
def test_encode(name, payload, expected):
    assert encode_command(name, payload) == expected


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("diagnostics", "1"),
        ("feeding_screw", "1"),
        ("target_temperature", "21.3"),
        ("target_temperature", "60"),
        ("power_level", "9"),
        ("power_level", "2.5"),
        ("eco_mode", "maybe"),
        ("eco_stop_hysteresis", "6"),
        ("eco_stop_hysteresis", "-1"),
        ("eco_stop_hysteresis", "1.5"),
        ("eco_stop_delay", "0"),
    ],
)
def test_encode_rejects(name, payload):
    with pytest.raises(ValueError):
        encode_command(name, payload)
