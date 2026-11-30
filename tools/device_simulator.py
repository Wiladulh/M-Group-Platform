"""Software simulator for Cashier and Vending devices (spec §15, acceptance test 14).

Implements the device side of two server contracts:
- HTTP heartbeat:   POST /api/v1/device/heartbeat   (Bearer token + X-Device-Id)
- WebSocket:        /ws/device  (hello -> hello_ok, ping/pong, ack, bind.* messages)

Scenarios that exist today:
    heartbeat   send periodic heartbeats
    ws          hold a WebSocket session; optionally answer bind.start with a scanned UID
    reconnect   drop and re-establish the WebSocket N times, checking hello_ok each time

Offline payment, catalog sync and shortfall scenarios depend on the vending payment
endpoints (not built yet) and are intentionally not implemented here.

Device keys are read from the DEVICE_KEY environment variable, never from argv.

Examples:
    export DEVICE_KEY='...'   # printed once by seed-minimal
    python tools/device_simulator.py heartbeat --base-url http://127.0.0.1:8000 --device CSH-001 --count 3
    python tools/device_simulator.py ws --base-url http://127.0.0.1:8000 --device CSH-001 --scan-uid 04A1B2C3
    python tools/device_simulator.py reconnect --base-url http://127.0.0.1:8000 --device VND-001 --rounds 3
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from urllib.parse import urlparse, urlunparse

import httpx
import websockets

FW_VERSION = "sim-0.1.0"
PING_INTERVAL_S = 10
HELLO_TIMEOUT_S = 10


def _envelope(message_type: str, data: dict, message_id: str | None = None) -> str:
    return json.dumps(
        {
            "v": 1,
            "id": message_id or str(uuid.uuid4()),
            "type": message_type,
            "ts": int(time.time()),
            "data": data,
        }
    )


def _ws_url(base_url: str) -> str:
    parsed = urlparse(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return urlunparse((scheme, parsed.netloc, "/ws/device", "", "", ""))


def _device_key() -> str:
    key = os.environ.get("DEVICE_KEY", "").strip()
    if not key:
        raise SystemExit(
            "ERROR: set DEVICE_KEY to the device key printed by seed-minimal."
        )
    return key


def _log(device: str, message: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    print(f"[{stamp}] {device}: {message}", flush=True)


def run_heartbeat(args: argparse.Namespace) -> int:
    headers = {"Authorization": f"Bearer {_device_key()}", "X-Device-Id": args.device}
    url = args.base_url.rstrip("/") + "/api/v1/device/heartbeat"
    mode = "vending" if args.device.startswith("VND") else "manual"
    start = time.monotonic()
    failures = 0
    with httpx.Client(timeout=10) as client:
        for index in range(args.count):
            body = {
                "fw_version": FW_VERSION,
                "mode": mode,
                "uptime": int(time.monotonic() - start),
                "rssi": -55,
                "free_heap": 180_000,
                "queue_len": 0,
                "reconnect_count": 0,
            }
            response = client.post(url, headers=headers, json=body)
            if response.status_code != 200:
                failures += 1
                _log(
                    args.device,
                    f"heartbeat {index + 1} failed: HTTP {response.status_code}",
                )
            else:
                _log(args.device, f"heartbeat {index + 1} ok: {response.text}")
            if index + 1 < args.count:
                time.sleep(args.interval)
    return 0 if failures == 0 else 1


async def _hello(ws, device: str) -> dict:
    hello = _envelope(
        "hello",
        {
            "device_id": device,
            "token": _device_key(),
            "fw_version": FW_VERSION,
            "mode": None,
        },
    )
    await ws.send(hello)
    raw = await asyncio.wait_for(ws.recv(), timeout=HELLO_TIMEOUT_S)
    message = json.loads(raw)
    if message.get("type") != "hello_ok":
        raise RuntimeError(f"expected hello_ok, got {message.get('type')}")
    return message


async def _ping_loop(ws, device: str) -> None:
    while True:
        await asyncio.sleep(PING_INTERVAL_S)
        await ws.send(_envelope("ping", {}))


async def _ws_session(
    args: argparse.Namespace, device: str, duration_s: float | None
) -> None:
    async with websockets.connect(
        _ws_url(args.base_url), open_timeout=HELLO_TIMEOUT_S
    ) as ws:
        ack = await _hello(ws, device)
        _log(device, f"hello_ok server_time={ack['data'].get('server_time_utc')}")
        pinger = asyncio.create_task(_ping_loop(ws, device))
        deadline = None if duration_s is None else time.monotonic() + duration_s
        try:
            while True:
                timeout = (
                    None if deadline is None else max(0.0, deadline - time.monotonic())
                )
                if timeout == 0.0:
                    return
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                except TimeoutError:
                    return
                message = json.loads(raw)
                await _handle(ws, device, message, args)
        finally:
            pinger.cancel()


async def _handle(ws, device: str, message: dict, args: argparse.Namespace) -> None:
    message_type = message.get("type")
    message_id = message.get("id", "")
    data = message.get("data", {})
    if message_type == "pong":
        return
    if message_type == "ping":
        await ws.send(_envelope("pong", {}, message_id=message_id))
        return
    if message_type == "bind.start":
        _log(
            device,
            f"bind.start session={data.get('session_uuid')} mode={data.get('mode')}",
        )
        if args.scan_uid:
            await ws.send(
                _envelope(
                    "bind.card_scanned",
                    {
                        "session_uuid": data.get("session_uuid"),
                        "uid": args.scan_uid,
                        "ts": int(time.time()),
                    },
                )
            )
            _log(device, f"sent bind.card_scanned uid=****{args.scan_uid[-4:]}")
    elif message_type in ("bind.done", "bind.error", "bind.cancel"):
        _log(device, f"{message_type}: {json.dumps(data, ensure_ascii=False)}")
    else:
        _log(device, f"received {message_type}")
    if message_id:
        await ws.send(_envelope("ack", {"id": message_id}))


def run_ws(args: argparse.Namespace) -> int:
    try:
        asyncio.run(_ws_session(args, args.device, duration_s=args.duration))
    except KeyboardInterrupt:
        pass
    return 0


def run_reconnect(args: argparse.Namespace) -> int:
    failures = 0
    for round_index in range(1, args.rounds + 1):

        async def one_round() -> None:
            async with websockets.connect(
                _ws_url(args.base_url), open_timeout=HELLO_TIMEOUT_S
            ) as ws:
                await _hello(ws, args.device)

        try:
            asyncio.run(one_round())
            _log(
                args.device,
                f"round {round_index}/{args.rounds}: connected and hello_ok",
            )
        except Exception as exc:  # noqa: BLE001 - report every failure in the run
            failures += 1
            _log(args.device, f"round {round_index}/{args.rounds}: FAILED {exc!r}")
        time.sleep(args.gap)
    return 0 if failures == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--base-url", default="http://127.0.0.1:8000")
        p.add_argument(
            "--device", required=True, help="device_id, e.g. CSH-001 or VND-001"
        )

    hb = sub.add_parser("heartbeat", help="send periodic heartbeats")
    common(hb)
    hb.add_argument("--count", type=int, default=3)
    hb.add_argument("--interval", type=float, default=10.0)
    hb.set_defaults(func=run_heartbeat)

    ws = sub.add_parser("ws", help="hold a WebSocket session")
    common(ws)
    ws.add_argument(
        "--duration",
        type=float,
        default=None,
        help="seconds; default runs until Ctrl+C",
    )
    ws.add_argument(
        "--scan-uid", default=None, help="UID to report when bind.start arrives"
    )
    ws.set_defaults(func=run_ws)

    rc = sub.add_parser("reconnect", help="drop and re-establish the WebSocket")
    common(rc)
    rc.add_argument("--rounds", type=int, default=3)
    rc.add_argument("--gap", type=float, default=2.0, help="seconds between rounds")
    rc.set_defaults(func=run_reconnect)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
