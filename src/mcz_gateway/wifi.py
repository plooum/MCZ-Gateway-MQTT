"""Watch over the Wi-Fi link to the stove's access point and repair it.

Monitoring only reads /proc and /sys, so it works everywhere (Docker included).
Controlling the link goes through NetworkManager (``nmcli``) and needs its
``network-control`` and ``enable-disable-wifi`` permissions: the installer gives
them to the service user with a polkit rule (scripts/50-mcz-gateway.rules).

Nothing here touches the saved NetworkManager profile: "release" and "no
automatic reconnection" are runtime device settings, gone at the next reboot,
and applied again from the state kept in the broker.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import WifiConfig

log = logging.getLogger(__name__)

SYS_NET = Path("/sys/class/net")
PROC_WIRELESS = Path("/proc/net/wireless")
# Longest wait between two repair attempts while the link stays down (seconds):
# the stove may simply be switched off at the mains for the summer.
MAX_RETRY_DELAY = 300.0
# At start, how long to wait for the release / auto-reconnect choices kept in the broker.
RESTORE_TIMEOUT = 30.0
NMCLI_TIMEOUT = 60.0

# Link states, from the gateway's point of view.
OK = "ok"  # websocket open
RELEASED = "released"  # freed on purpose from Home Assistant
WIFI_DOWN = "wifi_down"  # not associated with the stove's access point
STOVE_UNREACHABLE = "stove_unreachable"  # associated, but the stove does not answer
WEBSOCKET_DOWN = "websocket_down"  # the stove answers, its websocket does not
LINK_STATES = [OK, RELEASED, WIFI_DOWN, STOVE_UNREACHABLE, WEBSOCKET_DOWN]

Runner = Callable[..., Awaitable[tuple[int, str]]]


def parse_wireless(text: str, interface: str) -> tuple[int, int] | None:
    """(link quality in %, signal level in dBm) of an interface in /proc/net/wireless."""
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        if not sep or name.strip() != interface:
            continue
        values = rest.split()
        try:
            quality = float(values[1].rstrip("."))
            level = float(values[2].rstrip("."))
        except (IndexError, ValueError):
            return None
        return round(min(quality, 70) * 100 / 70), round(level)
    return None


def find_interface(sys_net: Path = SYS_NET) -> str | None:
    """The first Wi-Fi interface of this machine."""
    try:
        names = sorted(p.name for p in sys_net.iterdir())
    except OSError:
        return None
    for name in names:
        if (sys_net / name / "wireless").exists() or (sys_net / name / "phy80211").exists():
            return name
    return None


async def run_command(*args: str, timeout: float = NMCLI_TIMEOUT) -> tuple[int, str]:
    """Run a command; (exit code, stdout + stderr)."""
    env = {**os.environ, "LC_ALL": "C"}
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=env
        )
    except OSError as err:
        return 127, str(err)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, f"timed out after {timeout:.0f} s"
    return proc.returncode or 0, out.decode(errors="replace").strip()


async def tcp_reachable(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    try:
        await writer.wait_closed()
    except OSError:
        pass
    return True


class WifiSupervisor:
    """Checks the link every ``check_interval`` seconds and repairs it when allowed.

    Repair ladder, once the link has been down for ``reconnect_after`` seconds,
    with a growing delay between attempts: activate the connection again, then
    disconnect the interface first, then switch the Wi-Fi radio off and on.
    """

    def __init__(
        self,
        config: WifiConfig,
        stove_host: str,
        stove_port: int,
        stove_connected: Callable[[], bool],
        on_change: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_release: Callable[[bool], None] | None = None,
        on_link_up: Callable[[], None] | None = None,
        runner: Runner = run_command,
        reachable: Callable[[str, int], Awaitable[bool]] = tcp_reachable,
        sys_net: Path = SYS_NET,
        proc_wireless: Path = PROC_WIRELESS,
    ) -> None:
        self.config = config
        self.stove_host = stove_host
        self.stove_port = stove_port
        self.stove_connected = stove_connected
        self.on_change = on_change
        self.on_release = on_release
        self.on_link_up = on_link_up
        self._run = runner
        self._reachable = reachable
        self._sys_net = sys_net
        self._proc_wireless = proc_wireless

        self.interface: str | None = None
        self.connection: str | None = config.connection or None
        self.can_control = False
        self.released = False
        self.auto_reconnect = config.auto_reconnect
        self.connected = False
        self.quality: int | None = None
        self.signal: int | None = None
        self.link_state: str | None = None  # unknown until the first check
        self.reconnections = 0
        self.last_reconnect: str | None = None

        self.ready = asyncio.Event()  # set once the choices kept in the broker are known
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()
        self._down_since: float | None = None
        self._attempts = 0
        self._next_attempt = 0.0
        self._last_published: dict[str, Any] | None = None

    # ----------------------------------------------------------------- setup

    @property
    def available(self) -> bool:
        return self.interface is not None

    async def setup(self) -> None:
        self.interface = self.config.interface or find_interface(self._sys_net)
        if not self.interface:
            log.info("No Wi-Fi interface: Wi-Fi supervision disabled")
            return
        if not shutil.which("nmcli"):
            log.info("Wi-Fi %s: monitoring only (NetworkManager's nmcli not found)", self.interface)
            return
        code, out = await self._run("nmcli", "-t", "-f", "PERMISSION,VALUE", "general", "permissions")
        permissions = dict(line.rsplit(":", 1) for line in out.splitlines() if ":" in line) if code == 0 else {}
        needed = ("org.freedesktop.NetworkManager.network-control", "org.freedesktop.NetworkManager.enable-disable-wifi")
        if not all(permissions.get(name) == "yes" for name in needed):
            log.warning(
                "Wi-Fi %s: monitoring only, NetworkManager does not let this user control it "
                "(install scripts/50-mcz-gateway.rules in /etc/polkit-1/rules.d/)",
                self.interface,
            )
            return
        if not self.connection:
            self.connection = await self._find_connection()
        if not self.connection:
            log.warning("Wi-Fi %s: monitoring only, no NetworkManager connection to an MCZ-... network", self.interface)
            return
        self.can_control = True
        log.info("Wi-Fi %s: supervising connection %s", self.interface, self.connection)

    async def _find_connection(self) -> str | None:
        code, out = await self._run("nmcli", "-t", "-f", "NAME,TYPE", "connection", "show")
        if code != 0:
            return None
        for line in out.splitlines():
            name, _, kind = line.rpartition(":")
            if kind != "802-11-wireless":
                continue
            code, ssid = await self._run("nmcli", "-g", "802-11-wireless.ssid", "connection", "show", name)
            if code == 0 and ssid.startswith("MCZ"):
                return name.replace("\\:", ":")
        return None

    def restore(self, released: Any, auto_reconnect: Any) -> None:
        """Choices made from Home Assistant before a restart, read back from the broker."""
        if self.ready.is_set():
            return
        if isinstance(released, bool):
            self.released = released
        if isinstance(auto_reconnect, bool):
            self.auto_reconnect = auto_reconnect
        if released is None and auto_reconnect is None:
            log.info("No Wi-Fi choices in the broker: released=no, auto_reconnect=%s", self.auto_reconnect)
        else:
            log.info("Wi-Fi choices from the broker: released=%s, auto_reconnect=%s", self.released, self.auto_reconnect)
        self.ready.set()

    # ------------------------------------------------------------------ loop

    async def run(self) -> None:
        if not self.available:
            return
        try:
            await asyncio.wait_for(self.ready.wait(), RESTORE_TIMEOUT)
        except asyncio.TimeoutError:
            log.info("No Wi-Fi choices in the broker: released=no, auto_reconnect=%s", self.auto_reconnect)
            self.ready.set()
        if self.can_control:
            async with self._lock:
                await self._apply_choices()
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - supervision must go on
                log.exception("Wi-Fi check failed")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), self.config.check_interval)
            except asyncio.TimeoutError:
                pass

    async def tick(self) -> None:
        async with self._lock:
            await self.check()
            await self._maybe_repair()
        await self._publish()

    async def check(self) -> None:
        self.connected = self._operstate() == "up"
        try:
            reading = parse_wireless(self._proc_wireless.read_text(), self.interface or "")
        except OSError:
            reading = None
        self.quality, self.signal = reading if (reading and self.connected) else (None, None)
        if self.released:
            state = RELEASED
        elif self.stove_connected():
            state = OK
        elif not self.connected:
            state = WIFI_DOWN
        elif not await self._reachable(self.stove_host, self.stove_port):
            state = STOVE_UNREACHABLE
        else:
            state = WEBSOCKET_DOWN
        if state != self.link_state and self.link_state is not None:
            log.info("Stove link: %s -> %s", self.link_state, state)
            if state == WEBSOCKET_DOWN and self.link_state in (WIFI_DOWN, STOVE_UNREACHABLE) and self.on_link_up:
                self.on_link_up()  # the stove answers again: reconnect its websocket now
        self.link_state = state

    def _operstate(self) -> str:
        try:
            return (self._sys_net / (self.interface or "") / "operstate").read_text().strip()
        except OSError:
            return "unknown"

    async def _maybe_repair(self) -> None:
        if self.link_state not in (WIFI_DOWN, STOVE_UNREACHABLE):
            self._down_since = None
            self._attempts = 0
            return
        now = time.monotonic()
        if self._down_since is None:
            self._down_since = now
        if not (self.can_control and self.auto_reconnect and not self.released):
            return
        if now - self._down_since < self.config.reconnect_after or now < self._next_attempt:
            return
        level = min(self._attempts, 2)
        self._attempts += 1
        delay = min(self.config.reconnect_after * 2 ** (self._attempts - 1), MAX_RETRY_DELAY)
        self._next_attempt = now + delay
        log.warning("Stove link %s for %.0f s: Wi-Fi repair, step %d", self.link_state, now - self._down_since, level + 1)
        await self._repair(level)

    async def _repair(self, level: int) -> None:
        self.reconnections += 1
        self.last_reconnect = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if level >= 1:
            await self._nmcli("device", "disconnect", self.interface or "")
        if level >= 2:
            await self._nmcli("radio", "wifi", "off")
            await asyncio.sleep(3)
            await self._nmcli("radio", "wifi", "on")
            await asyncio.sleep(5)
        await self._connection_up()

    # -------------------------------------------------------------- controls

    async def handle(self, name: str, payload: str) -> None:
        """Commands from MQTT: wifi_link (ON/OFF), wifi_auto_reconnect (ON/OFF), wifi_reconnect."""
        if not self.can_control:
            log.warning("Command %s ignored: the Wi-Fi link cannot be controlled", name)
            return
        on = payload.strip().upper() in ("ON", "1", "TRUE", "PRESS")
        async with self._lock:
            if name == "wifi_link":
                if on:
                    await self._connect()
                else:
                    await self._release()
            elif name == "wifi_auto_reconnect":
                self.auto_reconnect = on
                log.info("Wi-Fi automatic reconnection %s", "on" if on else "off")
                await self._apply_autoconnect()
            elif name == "wifi_reconnect":
                await self._connect()
            else:
                log.warning("Unknown Wi-Fi command %s", name)
                return
        self._wake.set()
        await self._publish()

    async def _connect(self) -> None:
        log.info("Connecting the stove's Wi-Fi (%s)", self.connection)
        was_released = self.released
        self.released = False
        self._attempts = 0
        self._next_attempt = 0.0
        await self._connection_up()
        # Only now: the websocket would time out while the interface waits for its address.
        if self.on_release and was_released:
            self.on_release(False)

    async def _release(self) -> None:
        log.info("Releasing the stove's Wi-Fi (%s)", self.connection)
        self.released = True
        if self.on_release:
            self.on_release(True)
        await self._nmcli("device", "disconnect", self.interface or "")

    async def _apply_choices(self) -> None:
        if self.released:
            if self.on_release:
                self.on_release(True)
            if self._operstate() == "up":
                await self._nmcli("device", "disconnect", self.interface or "")
            else:
                await self._nmcli("device", "set", self.interface or "", "autoconnect", "no")
        else:
            await self._apply_autoconnect()

    async def _apply_autoconnect(self) -> None:
        # NetworkManager reconnects by itself too: off must stop it as well.
        if not self.released:
            await self._nmcli("device", "set", self.interface or "", "autoconnect", "yes" if self.auto_reconnect else "no")

    async def _connection_up(self) -> None:
        await self._nmcli("connection", "up", self.connection or "", "ifname", self.interface or "")
        # Activating by hand allows autoconnect again on the device.
        await self._apply_autoconnect()

    async def _nmcli(self, *args: str) -> bool:
        code, out = await self._run("nmcli", *args)
        if code != 0:
            log.warning("nmcli %s failed (%d): %s", " ".join(args), code, out)
        return code == 0

    # ---------------------------------------------------------------- state

    def as_dict(self) -> dict[str, Any]:
        return {
            "interface": self.interface,
            "connection": self.connection,
            "controllable": self.can_control,
            "connected": self.connected,
            "signal": self.signal,
            "quality": self.quality,
            "link_state": self.link_state,
            "released": self.released,
            "auto_reconnect": self.auto_reconnect,
            "reconnections": self.reconnections,
            "last_reconnect": self.last_reconnect,
        }

    async def _publish(self) -> None:
        state = self.as_dict()
        if self.on_change and self.ready.is_set() and state != self._last_published:
            self._last_published = state
            await self.on_change(state)

    def force_publish(self) -> None:
        self._last_published = None
