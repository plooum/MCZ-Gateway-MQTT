"""Configuration file (TOML)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

DEFAULT_PATH = Path("/etc/mcz-gateway/config.toml")


@dataclass
class StoveConfig:
    host: str = "192.168.120.1"
    port: int = 81
    poll_interval: float = 10.0


@dataclass
class MqttConfig:
    host: str = ""
    port: int = 1883
    username: str = ""
    password: str = ""
    client_id: str = "mcz-gateway"
    base_topic: str = "mcz_gateway"
    discovery: bool = True
    discovery_prefix: str = "homeassistant"


@dataclass
class DeviceConfig:
    id: str = "mcz_stove"
    name: str = "Pellet stove"
    model: str = "MCZ Maestro"


@dataclass
class Config:
    stove: StoveConfig = field(default_factory=StoveConfig)
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    device: DeviceConfig = field(default_factory=DeviceConfig)
    log_level: str = "INFO"
    # Publish every raw frame on <base_topic>/raw/<type>, to help find new fields.
    publish_raw: bool = True


def _fill(target, values: dict, section: str) -> None:
    known = {f.name for f in fields(target)}
    for key, value in values.items():
        if key not in known:
            raise ValueError(f"unknown option [{section}] {key}")
        setattr(target, key, value)


def load(path: Path | None) -> Config:
    config = Config()
    if path is None:
        return config
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    for section in ("stove", "mqtt", "device"):
        _fill(getattr(config, section), data.pop(section, {}), section)
    _fill(config, data, "general")
    return config
