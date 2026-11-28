"""Command line: `mcz-gateway run` and the read-only `mcz-gateway probe` tools."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from pathlib import Path

import websockets

from . import __version__, config as config_mod
from .protocol import (
    INFO_FIELDS_BY_INDEX,
    MESSAGE_TYPES,
    READ_INFO,
    READ_REQUEST_RE,
    decode_info,
    split_message,
)


def _load_config(path: str | None) -> config_mod.Config:
    if path:
        return config_mod.load(Path(path))
    try:
        return config_mod.load(config_mod.DEFAULT_PATH)
    except FileNotFoundError:
        return config_mod.Config()
    except PermissionError:
        # Readable by root and the service user only: the probe works without it.
        print(f"note: cannot read {config_mod.DEFAULT_PATH}, using defaults", file=sys.stderr)
        return config_mod.Config()


async def _connect(host: str, port: int):
    return await websockets.connect(f"ws://{host}:{port}", open_timeout=10, compression=None)


async def _read_info(ws, timeout: float = 6.0) -> str:
    await ws.send(READ_INFO)
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("the stove did not send an info frame")
        message = await asyncio.wait_for(ws.recv(), remaining)
        if split_message(message)[0] == "01":
            return message


async def probe_read(host: str, port: int) -> None:
    async with await _connect(host, port) as ws:
        message = await _read_info(ws)
    _, raw_fields = split_message(message)
    data = decode_info(message)
    print(f"Raw ({len(raw_fields)} fields): {message}\n")
    for index, raw in enumerate(raw_fields, start=1):
        field = INFO_FIELDS_BY_INDEX.get(index)
        key = field.key if field else f"field_{index}"
        print(f"{index:3d}  {key:28s} {raw:>10s}  {data.get(key)!r}")
    print()
    for key in ("stove_state_text", "hvac_mode", "hvac_action", "power", "error", "diagnostics"):
        print(f"     {key:28s} {data[key]!r}")


async def probe_watch(host: str, port: int, interval: float) -> None:
    """Print the fields that change between polls: change things on the stove and watch."""
    previous: list[str] | None = None
    async with await _connect(host, port) as ws:
        while True:
            message = await _read_info(ws)
            _, raw_fields = split_message(message)
            stamp = time.strftime("%H:%M:%S")
            if previous is None:
                print(f"{stamp}  first frame, {len(raw_fields)} fields")
            else:
                for index, raw in enumerate(raw_fields, start=1):
                    old = previous[index - 1] if index <= len(previous) else None
                    if raw != old:
                        field = INFO_FIELDS_BY_INDEX.get(index)
                        key = field.key if field else f"field_{index}"
                        print(f"{stamp}  {index:3d} {key:28s} {old} -> {raw}")
            sys.stdout.flush()
            previous = raw_fields
            await asyncio.sleep(interval)


async def probe_listen(host: str, port: int, requests: list[str], duration: float, log_file: str | None) -> None:
    """Send read requests and print every frame the stove sends, whatever its type."""
    for request in requests:
        if not READ_REQUEST_RE.match(request):
            raise SystemExit(f"refused: {request!r} is not a read request (C|Recupero...)")
    out = open(log_file, "a", encoding="utf-8") if log_file else None
    try:
        async with await _connect(host, port) as ws:
            for request in requests:
                print(f">>> {request}")
                await ws.send(request)
            deadline = time.monotonic() + duration
            while (remaining := deadline - time.monotonic()) > 0:
                try:
                    message = await asyncio.wait_for(ws.recv(), remaining)
                except asyncio.TimeoutError:
                    break
                msg_type, fields = split_message(message)
                line = f"{time.strftime('%H:%M:%S')}  <<< type {msg_type} ({MESSAGE_TYPES.get(msg_type, 'unknown')}), {len(fields)} fields: {message}"
                print(line)
                if out:
                    out.write(line + "\n")
    finally:
        if out:
            out.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mcz-gateway", description="Local MQTT gateway for MCZ Maestro stoves")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-c", "--config", help=f"configuration file (default {config_mod.DEFAULT_PATH})")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="run the gateway")
    probe = sub.add_parser("probe", help="read-only tools to explore the stove")
    probe.add_argument("--host", help="stove address (default from the configuration, else 192.168.120.1)")
    probe_sub = probe.add_subparsers(dest="probe_command", required=True)
    probe_sub.add_parser("read", help="read and decode one info frame")
    watch = probe_sub.add_parser("watch", help="print the info fields that change")
    watch.add_argument("-i", "--interval", type=float, default=3.0)
    listen = probe_sub.add_parser("listen", help="send read requests (C|Recupero...) and print every frame")
    listen.add_argument("requests", nargs="*", default=[READ_INFO])
    listen.add_argument("-d", "--duration", type=float, default=10.0)
    listen.add_argument("-o", "--output", help="also append the frames to this file")
    args = parser.parse_args(argv)

    config = _load_config(args.config)
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Never log the websockets library's frame dumps, even in DEBUG.
    logging.getLogger("websockets").setLevel(logging.WARNING)

    try:
        if args.command == "run":
            from .gateway import Gateway

            asyncio.run(Gateway(config).run())
        else:
            host = args.host or config.stove.host
            port = config.stove.port
            if args.probe_command == "read":
                asyncio.run(probe_read(host, port))
            elif args.probe_command == "watch":
                asyncio.run(probe_watch(host, port, args.interval))
            else:
                asyncio.run(probe_listen(host, port, args.requests, args.duration, args.output))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
