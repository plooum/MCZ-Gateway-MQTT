"""Home Assistant MQTT discovery payloads."""

from __future__ import annotations

from typing import Any

from . import __version__
from .config import Config


def _value(key: str) -> str:
    return "{{ value_json.%s }}" % key


# Entities published by older versions: their discovery topics are emptied so
# Home Assistant removes them. (component, object_id)
OBSOLETE = [("sensor", "power_level")]


def obsolete_topics(config: Config) -> list[str]:
    prefix = config.mqtt.discovery_prefix
    return [f"{prefix}/{component}/{config.device.id}/{object_id}/config" for component, object_id in OBSOLETE]


def discovery_messages(config: Config, firmware: str | None = None) -> list[tuple[str, dict[str, Any]]]:
    """(topic, payload) for every entity of the stove."""
    base = config.mqtt.base_topic
    dev_id = config.device.id
    prefix = config.mqtt.discovery_prefix
    state = f"{base}/state"
    device: dict[str, Any] = {
        "identifiers": [dev_id],
        "name": config.device.name,
        "manufacturer": "MCZ",
        "model": config.device.model,
    }
    if firmware:
        device["sw_version"] = firmware
    common = {
        "device": device,
        "availability": [
            {"topic": f"{base}/status"},
            {"topic": f"{base}/stove"},
        ],
        "availability_mode": "all",
        "origin": {
            "name": "MCZ-Gateway-MQTT",
            "sw_version": __version__,
            "support_url": "https://github.com/plooum/MCZ-Gateway-MQTT",
        },
    }
    messages: list[tuple[str, dict[str, Any]]] = []

    def add(component: str, object_id: str, payload: dict[str, Any]) -> None:
        payload = {**common, **payload, "unique_id": f"{dev_id}_{object_id}"}
        payload.setdefault("object_id", f"{dev_id}_{object_id}")
        messages.append((f"{prefix}/{component}/{dev_id}/{object_id}/config", payload))

    add(
        "climate",
        "climate",
        {
            "name": None,
            "icon": "mdi:fireplace",
            "modes": ["off", "heat"],
            "mode_state_topic": state,
            "mode_state_template": _value("hvac_mode"),
            "mode_command_topic": f"{base}/set/hvac_mode",
            "action_topic": state,
            "action_template": _value("hvac_action"),
            "current_temperature_topic": state,
            "current_temperature_template": _value("ambient_temperature"),
            "temperature_state_topic": state,
            "temperature_state_template": _value("target_temperature"),
            "temperature_command_topic": f"{base}/set/target_temperature",
            "min_temp": 5,
            "max_temp": 40,
            "temp_step": 0.5,
            "precision": 0.5,
            "temperature_unit": "C",
            "preset_modes": ["eco"],
            "preset_mode_state_topic": state,
            "preset_mode_value_template": "{{ 'eco' if value_json.eco_mode else 'none' }}",
            "preset_mode_command_topic": f"{base}/set/preset_mode",
        },
    )

    def switch(key: str, name: str, icon: str, category: str | None = None) -> None:
        payload = {
            "name": name,
            "icon": icon,
            "state_topic": state,
            "value_template": "{{ 'ON' if value_json.%s else 'OFF' }}" % key,
            "command_topic": f"{base}/set/{key}",
        }
        if category:
            payload["entity_category"] = category
        add("switch", key, payload)

    switch("power", "Power", "mdi:power")
    switch("eco_mode", "Eco mode", "mdi:leaf")
    switch("control_mode", "Automatic mode", "mdi:thermostat-auto")
    switch("chronostat", "Chronostat", "mdi:calendar-clock")
    switch("silent_mode", "Silent mode", "mdi:volume-off")
    switch("sound_effects", "Sound effects", "mdi:volume-high", "config")

    def number(
        key: str, name: str, minimum: int, maximum: int, unit: str | None, icon: str, category: str | None = "config"
    ) -> None:
        payload = {
            "name": name,
            "icon": icon,
            "state_topic": state,
            "value_template": _value(key),
            "command_topic": f"{base}/set/{key}",
            "min": minimum,
            "max": maximum,
            "step": 1,
            "mode": "box" if category else "slider",
        }
        if unit:
            payload["unit_of_measurement"] = unit
        if category:
            payload["entity_category"] = category
        add("number", key, payload)

    # In automatic mode the stove may change it itself.
    number("power_level", "Power level", 1, 5, None, "mdi:fire-circle", category=None)

    # Stove database settings (see protocol.DATABASE_COMMANDS).
    number("eco_stop_hysteresis", "Eco restart hysteresis", 0, 5, "°C", "mdi:thermometer-chevron-down")
    number("eco_stop_delay", "Eco stop delay", 1, 30, "min", "mdi:timer-sand")

    def sensor(key: str, name: str, **extra: Any) -> None:
        add("sensor", key, {"name": name, "state_topic": state, "value_template": _value(key), **extra})

    temp = {"device_class": "temperature", "unit_of_measurement": "°C", "state_class": "measurement"}
    sensor("ambient_temperature", "Ambient temperature", **temp)
    sensor("fume_temperature", "Fume temperature", icon="mdi:smoke", **temp)
    sensor("motherboard_temperature", "Motherboard temperature", entity_category="diagnostic", **temp)
    sensor("stove_state_text", "State", icon="mdi:fire")
    sensor("stove_state", "State code", entity_category="diagnostic", icon="mdi:numeric")
    sensor(
        "error",
        "Error",
        icon="mdi:alert",
        value_template="{{ value_json.error or 'OK' }}",
    )
    sensor("front_fan", "Front fan", icon="mdi:fan")
    sensor("ducted_fan_1", "Ducted fan 1", icon="mdi:fan", entity_category="diagnostic")
    sensor("ducted_fan_2", "Ducted fan 2", icon="mdi:fan", entity_category="diagnostic")
    hours = {"device_class": "duration", "unit_of_measurement": "h", "entity_category": "diagnostic"}
    sensor("total_operating_hours", "Operating hours", state_class="total_increasing", **hours)
    sensor("hours_to_service", "Hours to service", icon="mdi:wrench-clock", **hours)
    sensor(
        "ignitions",
        "Ignitions",
        icon="mdi:counter",
        state_class="total_increasing",
        entity_category="diagnostic",
    )
    return messages
