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

# Wi-Fi link entities, by the feature they need (see Gateway._wifi_features).
WIFI_ENTITIES = {
    "monitor": [
        ("binary_sensor", "wifi_connected"),
        ("sensor", "wifi_signal"),
        ("sensor", "link_state"),
        ("sensor", "wifi_reconnections"),
    ],
    "control": [
        ("switch", "wifi_link"),
        ("switch", "wifi_auto_reconnect"),
        ("button", "wifi_reconnect"),
    ],
}


def obsolete_topics(config: Config, wifi: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """Discovery topics to empty: entities of older versions, Wi-Fi entities not offered."""
    prefix = config.mqtt.discovery_prefix
    entities = list(OBSOLETE)
    for feature, items in WIFI_ENTITIES.items():
        if feature not in wifi:
            entities += items
    return [f"{prefix}/{component}/{config.device.id}/{object_id}/config" for component, object_id in entities]


def discovery_messages(
    config: Config, firmware: str | None = None, wifi: set[str] | frozenset[str] = frozenset()
) -> list[tuple[str, dict[str, Any]]]:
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

    # Wi-Fi link: available whenever the gateway runs, above all while the stove is not.
    wifi_topic = f"{base}/wifi"
    gateway_only = {"availability": [{"topic": f"{base}/status"}], "availability_mode": "all"}
    if "monitor" in wifi:
        add(
            "binary_sensor",
            "wifi_connected",
            {
                **gateway_only,
                "name": "Stove Wi-Fi",
                "device_class": "connectivity",
                "entity_category": "diagnostic",
                "state_topic": wifi_topic,
                "value_template": "{{ 'ON' if value_json.connected else 'OFF' }}",
                "json_attributes_topic": wifi_topic,
            },
        )
        add(
            "sensor",
            "wifi_signal",
            {
                **gateway_only,
                "name": "Wi-Fi signal",
                "device_class": "signal_strength",
                "unit_of_measurement": "dBm",
                "state_class": "measurement",
                "entity_category": "diagnostic",
                "state_topic": wifi_topic,
                "value_template": _value("signal"),  # null renders "None": unknown
            },
        )
        add(
            "sensor",
            "link_state",
            {
                **gateway_only,
                "name": "Stove link",
                "icon": "mdi:lan-connect",
                "device_class": "enum",
                "options": ["ok", "released", "wifi_down", "stove_unreachable", "websocket_down"],
                "entity_category": "diagnostic",
                "state_topic": wifi_topic,
                "value_template": _value("link_state"),
            },
        )
        add(
            "sensor",
            "wifi_reconnections",
            {
                **gateway_only,
                "name": "Wi-Fi repairs",
                "icon": "mdi:wifi-refresh",
                "state_class": "total_increasing",
                "entity_category": "diagnostic",
                "state_topic": wifi_topic,
                "value_template": _value("reconnections"),
            },
        )
    if "control" in wifi:
        add(
            "switch",
            "wifi_link",
            {
                **gateway_only,
                "name": "Stove Wi-Fi link",
                "icon": "mdi:wifi",
                "entity_category": "config",
                "state_topic": wifi_topic,
                "value_template": "{{ 'OFF' if value_json.released else 'ON' }}",
                "command_topic": f"{base}/set/wifi_link",
            },
        )
        add(
            "switch",
            "wifi_auto_reconnect",
            {
                **gateway_only,
                "name": "Wi-Fi auto-reconnect",
                "icon": "mdi:wifi-sync",
                "entity_category": "config",
                "state_topic": wifi_topic,
                "value_template": "{{ 'ON' if value_json.auto_reconnect else 'OFF' }}",
                "command_topic": f"{base}/set/wifi_auto_reconnect",
            },
        )
        add(
            "button",
            "wifi_reconnect",
            {
                **gateway_only,
                "name": "Reconnect Wi-Fi",
                "icon": "mdi:wifi-refresh",
                "entity_category": "config",
                "command_topic": f"{base}/set/wifi_reconnect",
                "payload_press": "PRESS",
            },
        )
    return messages
