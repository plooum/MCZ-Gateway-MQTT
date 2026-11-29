import json

import pytest

from mcz_gateway import config as config_mod
from mcz_gateway.discovery import discovery_messages


def test_discovery_topics_and_ids():
    cfg = config_mod.Config()
    messages = discovery_messages(cfg, firmware="1.10.11")
    topics = [topic for topic, _ in messages]
    assert "homeassistant/climate/mcz_stove/climate/config" in topics
    assert "homeassistant/switch/mcz_stove/eco_mode/config" in topics
    ids = [payload["unique_id"] for _, payload in messages]
    assert len(ids) == len(set(ids))
    climate = dict(messages)["homeassistant/climate/mcz_stove/climate/config"]
    assert climate["device"]["sw_version"] == "1.10.11"
    assert climate["mode_command_topic"] == "mcz_gateway/set/hvac_mode"
    json.dumps(messages)  # serialisable
    assert "homeassistant/number/mcz_stove/power_level/config" in topics
    assert "homeassistant/sensor/mcz_stove/power_level/config" not in topics


def test_obsolete_topics():
    from mcz_gateway.discovery import obsolete_topics

    assert obsolete_topics(config_mod.Config(), {"monitor", "control"}) == ["homeassistant/sensor/mcz_stove/power_level/config"]


def test_load_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[stove]\nhost = "10.0.0.5"\n[mqtt]\nhost = "broker"\nusername = "u"\n[device]\nname = "Salon"\n'
        'log_level = "DEBUG"\n'
    )
    # log_level after [device] belongs to the device table: TOML rule, rejected.
    with pytest.raises(ValueError):
        config_mod.load(path)
    path.write_text('log_level = "DEBUG"\n[stove]\nhost = "10.0.0.5"\n[mqtt]\nhost = "broker"\n')
    cfg = config_mod.load(path)
    assert cfg.stove.host == "10.0.0.5"
    assert cfg.mqtt.host == "broker"
    assert cfg.log_level == "DEBUG"
    assert cfg.stove.port == 81


def test_example_config_is_valid():
    from pathlib import Path

    cfg = config_mod.load(Path(__file__).parent.parent / "config.example.toml")
    assert cfg.stove.host == "192.168.120.1"
