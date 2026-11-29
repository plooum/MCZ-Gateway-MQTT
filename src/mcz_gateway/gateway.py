"""Bridge between the stove and an MQTT broker."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import aiomqtt

from .config import Config
from .discovery import discovery_messages, obsolete_topics
from .protocol import (
    DATABASE_COMMANDS,
    MESSAGE_TYPES,
    decode_extra,
    decode_info,
    encode_command,
    parse_bool,
    split_message,
)
from .stove import StoveClient
from .wifi import WifiSupervisor

WIFI_COMMANDS = ("wifi_link", "wifi_auto_reconnect", "wifi_reconnect")

log = logging.getLogger(__name__)

# Availability is published again this often (seconds), in case a retained
# message was lost: broker restarted without persistence, ACL fixed later...
AVAILABILITY_INTERVAL = 60
# How long to wait for our own retained state at startup (seconds).
RECOVERY_TIMEOUT = 3
# At most one "publication refused" warning per this many seconds.
REFUSAL_LOG_INTERVAL = 300


class Gateway:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.base = config.mqtt.base_topic
        self.state_topic = f"{self.base}/state"
        self.wifi_topic = f"{self.base}/wifi"
        self.client: aiomqtt.Client | None = None
        self.state: dict[str, Any] = {}
        # Last extra-parameters frame, merged into every published state.
        self.extra: dict[str, Any] = {}
        self.firmware: str | None = None
        # hvac_mode left in the broker by the previous run: the stove alone cannot
        # tell "switched off" from "eco pause" while extinguishing or cooling.
        self.previous_mode: str | None = None
        self._recovered = asyncio.Event()
        self._last_refusal_log = 0.0
        self.stove = StoveClient(
            config.stove.host,
            config.stove.port,
            config.stove.poll_interval,
            on_message=self._on_stove_message,
            on_status=self._on_stove_status,
        )
        self.wifi = WifiSupervisor(
            config.wifi,
            config.stove.host,
            config.stove.port,
            stove_connected=lambda: self.stove.connected,
            on_change=self._on_wifi_change,
            on_release=lambda released: self.stove.set_enabled(not released),
            on_link_up=self.stove.retry_now,
        )

    async def run(self) -> None:
        await self.wifi.setup()
        tasks = [asyncio.create_task(self.stove.run()), asyncio.create_task(self.wifi.run())]
        try:
            await self._mqtt_loop()
        finally:
            for task in tasks:
                task.cancel()

    # ------------------------------------------------------------- MQTT side

    async def _mqtt_loop(self) -> None:
        mqtt = self.config.mqtt
        if not mqtt.host:
            raise SystemExit("mqtt.host is not set in the configuration")
        will = aiomqtt.Will(f"{self.base}/status", "offline", qos=1, retain=True)
        while True:
            try:
                client = aiomqtt.Client(
                    hostname=mqtt.host,
                    port=mqtt.port,
                    username=mqtt.username or None,
                    password=mqtt.password or None,
                    identifier=mqtt.client_id,
                    will=will,
                    # MQTT 5: the broker says when it refuses a publication.
                    protocol=aiomqtt.ProtocolVersion.V5,
                )
                self._watch_refusals(client)
                async with client:
                    log.info("Connected to the MQTT broker %s:%s", mqtt.host, mqtt.port)
                    self.client = client
                    if not self._recovered.is_set():
                        await client.subscribe(self.state_topic, qos=1)
                        asyncio.get_running_loop().call_later(RECOVERY_TIMEOUT, self._recovered.set)
                    if self.wifi.available and not self.wifi.ready.is_set():
                        await client.subscribe(self.wifi_topic, qos=1)
                        asyncio.get_running_loop().call_later(RECOVERY_TIMEOUT, self._wifi_restore_timeout)
                    await self._publish_availability()
                    await self._publish_discovery()
                    if self.state:
                        await self._publish_state()
                    if self.wifi.ready.is_set():
                        await self._publish_wifi()
                    await client.subscribe(f"{self.base}/set/+", qos=1)
                    await client.subscribe(f"{mqtt.discovery_prefix}/status")
                    heartbeat = asyncio.create_task(self._availability_heartbeat())
                    try:
                        async for message in client.messages:
                            await self._on_mqtt_message(message)
                    finally:
                        heartbeat.cancel()
            except aiomqtt.MqttError as err:
                log.warning("MQTT connection lost: %s; retrying in 5 s", err)
            finally:
                self.client = None
            await asyncio.sleep(5)

    def _watch_refusals(self, client: aiomqtt.Client) -> None:
        """Log when the broker refuses a publication (usually its ACL)."""
        paho = getattr(client, "_client", None)
        original = getattr(paho, "on_publish", None)
        if paho is None or original is None:
            return

        def on_publish(paho_client, userdata, mid, reason_code, properties):
            if getattr(reason_code, "is_failure", False):
                now = asyncio.get_running_loop().time()
                if now - self._last_refusal_log > REFUSAL_LOG_INTERVAL:
                    self._last_refusal_log = now
                    log.warning(
                        "The broker refused a publication (%s): allow this account to "
                        "write %s/# and %s/# in the broker's ACL",
                        reason_code,
                        self.base,
                        self.config.mqtt.discovery_prefix,
                    )
            original(paho_client, userdata, mid, reason_code, properties)

        paho.on_publish = on_publish

    async def _availability_heartbeat(self) -> None:
        while True:
            await asyncio.sleep(AVAILABILITY_INTERVAL)
            await self._publish_availability()

    async def _publish_availability(self) -> None:
        await self._publish(f"{self.base}/status", "online", retain=True)
        await self._publish_stove_status()

    async def _publish(self, topic: str, payload: str, retain: bool = False, qos: int = 1) -> None:
        if self.client is None:
            return
        try:
            await self.client.publish(topic, payload, qos=qos, retain=retain)
        except aiomqtt.MqttError as err:
            log.debug("Publish to %s failed: %s", topic, err)

    async def _publish_discovery(self) -> None:
        if not self.config.mqtt.discovery:
            return
        wifi = self._wifi_features()
        for topic in obsolete_topics(self.config, wifi):
            await self._publish(topic, "", retain=True)
        for topic, payload in discovery_messages(self.config, self.firmware, wifi):
            await self._publish(topic, json.dumps(payload), retain=True)

    async def _publish_state(self) -> None:
        await self._publish(f"{self.base}/state", json.dumps(self.state), retain=True)

    async def _publish_stove_status(self) -> None:
        status = "online" if self.stove.connected else "offline"
        await self._publish(f"{self.base}/stove", status, retain=True)

    async def _on_mqtt_message(self, message: aiomqtt.Message) -> None:
        topic = str(message.topic)
        payload = message.payload.decode(errors="replace") if isinstance(message.payload, bytes) else str(message.payload)
        if topic == self.state_topic:
            await self._recover_state(payload)
            return
        if topic == self.wifi_topic:
            await self._recover_wifi(payload)
            return
        if topic == f"{self.config.mqtt.discovery_prefix}/status":
            if payload == "online":
                log.info("Home Assistant restarted: publishing discovery again")
                await self._publish_discovery()
                await self._publish_state()
            return
        name = topic.rsplit("/", 1)[-1]
        if name in WIFI_COMMANDS:
            await self.wifi.handle(name, payload)
            return
        await self.handle_command(name, payload)

    async def handle_command(self, name: str, payload: str) -> None:
        if not self.stove.connected:
            log.warning("Command %s=%s ignored: the stove is not connected", name, payload)
            return
        try:
            if name == "hvac_mode":
                name, payload = "power", "1" if payload.strip().lower() == "heat" else "0"
            elif name == "preset_mode":
                name, payload = "eco_mode", "1" if payload.strip().lower() == "eco" else "0"
            message = encode_command(name, payload)
        except ValueError as err:
            log.warning("Command %s=%r rejected: %s", name, payload, err)
            return
        log.info("Command %s=%s -> %s", name, payload, message)
        await self.stove.send(message)
        if name == "power":
            # Show the requested mode straight away: the stove only reports
            # "extinguishing" or "checking" for a while.
            self.state["hvac_mode"] = "heat" if parse_bool(payload) else "off"
            self.state["power"] = self.state["hvac_mode"] == "heat"
            await self._publish_state()
        database = name in DATABASE_COMMANDS
        asyncio.get_running_loop().call_later(1.0, lambda: self.stove.request_poll(extra=database))

    # ------------------------------------------------------------- Wi-Fi side

    def _wifi_features(self) -> set[str]:
        features = set()
        if self.wifi.available:
            features.add("monitor")
        if self.wifi.can_control:
            features.add("control")
        return features

    async def _on_wifi_change(self, state: dict[str, Any]) -> None:
        await self._publish_wifi()

    async def _publish_wifi(self) -> None:
        await self._publish(self.wifi_topic, json.dumps(self.wifi.as_dict()), retain=True)

    async def _recover_wifi(self, payload: str) -> None:
        """Release and auto-reconnect choices of the previous run, once."""
        try:
            data = json.loads(payload)
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        self.wifi.restore(data.get("released"), data.get("auto_reconnect"))
        if self.client is not None:
            try:
                await self.client.unsubscribe(self.wifi_topic)
            except aiomqtt.MqttError:
                pass

    def _wifi_restore_timeout(self) -> None:
        if not self.wifi.ready.is_set():
            self.wifi.restore(None, None)

    # ------------------------------------------------------------ stove side

    async def _on_stove_status(self, connected: bool) -> None:
        log.info("Stove %s", "online" if connected else "offline")
        await self._publish_stove_status()

    async def _recover_state(self, payload: str) -> None:
        """Read back the retained state of the previous run, once."""
        if self._recovered.is_set():
            return
        try:
            mode = json.loads(payload).get("hvac_mode")
        except (ValueError, AttributeError):
            mode = None
        if mode in ("heat", "off"):
            self.previous_mode = mode
            log.info("Previous mode from the broker: %s", mode)
        self._recovered.set()
        if self.client is not None:
            try:
                await self.client.unsubscribe(self.state_topic)
            except aiomqtt.MqttError:
                pass

    async def _on_stove_message(self, message: str) -> None:
        msg_type, fields = split_message(message)
        if self.config.publish_raw:
            await self._publish(f"{self.base}/raw/{msg_type}", message, qos=0)
        if msg_type == "03":
            extra = decode_extra(message)
            if extra != self.extra:
                log.info("Extra parameters: %s", extra)
                self.extra = extra
                if self.state:
                    self.state.update(extra)
                    await self._publish_state()
            return
        if msg_type != "01":
            name = MESSAGE_TYPES.get(msg_type, "unknown")
            log.info("Frame of type %s (%s), %d fields: %s", msg_type, name, len(fields), message)
            return
        if not self._recovered.is_set():
            # Do not publish a guessed mode over the one the previous run left.
            try:
                await asyncio.wait_for(self._recovered.wait(), RECOVERY_TIMEOUT + 2)
            except asyncio.TimeoutError:
                self._recovered.set()
        state = decode_info(message, self.state.get("hvac_mode") or self.previous_mode)
        state.update(self.extra)
        if state["field_count"] != 60 and state["field_count"] != self.state.get("field_count"):
            log.info("Info frame has %d fields (60 known)", state["field_count"])
        firmware = state.get("firmware_version")
        if state != self.state:
            self.state = state
            await self._publish_state()
        if firmware and firmware != self.firmware:
            self.firmware = firmware
            await self._publish_discovery()
