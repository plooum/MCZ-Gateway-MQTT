"""Websocket connection to the stove: polling, command queue, reconnection."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

import websockets

from .protocol import READ_EXTRA, READ_INFO, split_message

# Seconds between two reads of the extra parameters (eco stop settings...).
EXTRA_INTERVAL = 300.0

log = logging.getLogger(__name__)

MessageHandler = Callable[[str], Awaitable[None]]
StatusHandler = Callable[[bool], Awaitable[None]]


class StoveClient:
    """Keeps one websocket open to the stove and polls it.

    The connection is dropped and reopened when the stove stops answering:
    no info frame for ``3 * poll_interval`` seconds.
    """

    def __init__(
        self,
        host: str,
        port: int = 81,
        poll_interval: float = 10.0,
        on_message: MessageHandler | None = None,
        on_status: StatusHandler | None = None,
    ) -> None:
        self.url = f"ws://{host}:{port}"
        self.poll_interval = poll_interval
        self.on_message = on_message
        self.on_status = on_status
        self.connected = False
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._poll_now = asyncio.Event()
        self._last_info = 0.0
        self._next_extra = 0.0
        self._enabled = asyncio.Event()
        self._enabled.set()
        self._disabled = asyncio.Event()
        self._retry = asyncio.Event()

    def retry_now(self) -> None:
        """Skip the wait before the next reconnection (the Wi-Fi just came back)."""
        self._retry.set()

    def set_enabled(self, enabled: bool) -> None:
        """Stop talking to the stove (Wi-Fi released on purpose), or start again."""
        if enabled:
            self._disabled.clear()
            self._enabled.set()
            self._retry.set()
        else:
            self._enabled.clear()
            self._disabled.set()
            self._retry.set()

    async def send(self, message: str) -> None:
        """Queue a message; it is sent as soon as the stove is connected."""
        await self._queue.put(message)

    def request_poll(self, extra: bool = False) -> None:
        """Read the stove now; with extra, also its extra parameters."""
        if extra:
            self._next_extra = 0.0
        self._poll_now.set()

    async def run(self) -> None:
        delay = 2.0
        while True:
            if not self._enabled.is_set():
                log.info("Stove link paused")
                await self._enabled.wait()
                delay = 2.0
            started = time.monotonic()
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - any failure means reconnect
                log.warning("Stove connection lost: %s", err or type(err).__name__)
            if self.connected and time.monotonic() - started > 60:
                delay = 2.0  # the link worked for a while: retry quickly
            await self._set_status(False)
            if not self._enabled.is_set():
                continue
            log.info("Reconnecting to the stove in %.0f s", delay)
            self._retry.clear()
            try:
                await asyncio.wait_for(self._retry.wait(), delay)
            except asyncio.TimeoutError:
                pass
            delay = min(delay * 2, 60.0)

    async def _session(self) -> None:
        log.info("Connecting to %s", self.url)
        async with websockets.connect(
            self.url,
            open_timeout=10,
            # The stove answers websocket pings with an invalid (masked) pong,
            # which closes the link: rely on the info-frame watchdog instead.
            ping_interval=None,
            compression=None,
            max_size=2**20,
        ) as ws:
            log.info("Connected to the stove")
            self._last_info = time.monotonic()
            await self._set_status(True)
            tasks = [
                asyncio.create_task(self._reader(ws)),
                asyncio.create_task(self._writer(ws)),
                asyncio.create_task(self._poller()),
                asyncio.create_task(self._watchdog()),
                asyncio.create_task(self._until_disabled()),
            ]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
                for task in done:
                    task.result()  # re-raise the failure
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _reader(self, ws) -> None:
        async for message in ws:
            if isinstance(message, bytes):
                message = message.decode(errors="replace")
            msg_type, _ = split_message(message)
            if msg_type == "01":
                self._last_info = time.monotonic()
            if self.on_message:
                try:
                    await self.on_message(message)
                except Exception:  # noqa: BLE001 - a bad frame must not drop the link
                    log.exception("Failed to handle stove message %r", message)
        raise ConnectionError("websocket closed by the stove")

    async def _writer(self, ws) -> None:
        while True:
            message = await self._queue.get()
            log.debug("Send %s", message)
            await ws.send(message)

    async def _poller(self) -> None:
        self._next_extra = 0.0  # read the extra parameters after each (re)connection
        while True:
            await self._queue.put(READ_INFO)
            if time.monotonic() >= self._next_extra:
                await self._queue.put(READ_EXTRA)
                self._next_extra = time.monotonic() + EXTRA_INTERVAL
            self._poll_now.clear()
            try:
                await asyncio.wait_for(self._poll_now.wait(), self.poll_interval)
            except asyncio.TimeoutError:
                pass

    async def _watchdog(self) -> None:
        limit = max(3 * self.poll_interval, 30.0)
        while True:
            await asyncio.sleep(5)
            if time.monotonic() - self._last_info > limit:
                raise TimeoutError(f"no info frame for {limit:.0f} s")

    async def _until_disabled(self) -> None:
        await self._disabled.wait()
        raise ConnectionError("link paused")

    async def _set_status(self, connected: bool) -> None:
        if connected == self.connected:
            return
        self.connected = connected
        if self.on_status:
            await self.on_status(connected)
