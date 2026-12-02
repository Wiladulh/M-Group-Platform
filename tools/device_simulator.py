"""Software simulator for Cashier and Vending devices (spec §15, acceptance test 14).

Implements the device side of two server contracts:
- HTTP heartbeat:   POST /api/v1/device/heartbeat   (Bearer token + X-Device-Id)
- WebSocket:        /ws/device  (hello -> hello_ok, ping/pong, ack, bind.* messages)

Scenarios:
    heartbeat   send periodic heartbeats
    ws          hold a WebSocket session; optionally answer bind.start with a scanned UID
    reconnect   drop and re-establish the WebSocket N times, checking hello_ok each time
    pay         one online payment (POST /api/v1/payments); PIN from CARD_PIN
    offline     queue offline payments, sync them as one batch, then resend the same batch
                and check the result of every item against the balance chain (acceptance §16.14)

Device keys are read from the DEVICE_KEY environment variable, never from argv.
Card PINs are read from CARD_PIN, never from argv.

Examples:
    export DEVICE_KEY='...'   # printed once by seed-minimal
    export CARD_PIN='4610'    # only for the pay scenario
    python tools/device_simulator.py pay --device CSH-001 --uid A1B2C3D4 --amount 2000
    python tools/device_simulator.py offline --device CSH-001 --uid A1B2C3D4 --amounts 3000,4000,9000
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


def _auth_headers(device: str, key: str) -> dict:
    return {"Authorization": f"Bearer {key}", "X-Device-Id": device}


def fetch_member_cache(client, device: str, key: str, since: int = 0) -> dict:
    response = client.get(
        "/api/v1/device/member-cache",
        params={"since": since},
        headers=_auth_headers(device, key),
    )
    if response.status_code != 200:
        raise RuntimeError(f"member-cache HTTP {response.status_code}: {response.text}")
    return response.json()


def pay_online(
    client,
    device: str,
    key: str,
    *,
    txn_uuid: str,
    uid: str,
    amount: int,
    pin: str,
    ts: int | None = None,
):
    body = {
        "txn_uuid": txn_uuid,
        "uid": uid,
        "amount": amount,
        "ts": int(time.time()) if ts is None else ts,
        "pin": pin,
    }
    return client.post(
        "/api/v1/payments", headers=_auth_headers(device, key), json=body
    )


def sync_batch(
    client, device: str, key: str, *, batch_uuid: str, items: list[dict]
) -> dict:
    response = client.post(
        "/api/v1/device/sync",
        headers=_auth_headers(device, key),
        json={"batch_uuid": batch_uuid, "items": items},
    )
    if response.status_code != 200:
        raise RuntimeError(f"sync HTTP {response.status_code}: {response.text}")
    return response.json()


def offline_scenario(
    client,
    device: str,
    key: str,
    uid: str,
    amounts: list[int],
    *,
    reverse: bool = True,
    now: int | None = None,
) -> list[tuple[str, bool, str]]:
    """Queue offline payments for one card, sync them, then resend the same batch.

    Items carry offline_ts one minute apart, earliest first. With reverse=True the batch is
    sent in the opposite order, so the server must apply them by offline_ts, not list order.
    Each item is checked against the running balance: an affordable item is ACCEPTED and
    lowers the balance, an unaffordable one is REJECTED with INSUFFICIENT_AT_SYNC and a
    shortfall record.
    """
    if not 1 <= len(amounts) <= 50:
        raise ValueError("offline batch needs 1 to 50 amounts")
    now = int(time.time()) if now is None else now
    cache = fetch_member_cache(client, device, key)
    entry = next((e for e in cache["entries"] if e["uid"] == uid), None)
    if entry is None:
        raise RuntimeError(f"UID {uid} is not in this device's member cache")
    before = entry["balance_snapshot"]

    count = len(amounts)
    items = [
        {
            "txn_uuid": str(uuid.uuid4()),
            "uid": uid,
            "price": amount,
            "offline_ts": now - (count - index) * 60,
            "pin_fail_events": 0,
        }
        for index, amount in enumerate(amounts)
    ]
    sent = list(reversed(items)) if reverse else list(items)
    first = sync_batch(client, device, key, batch_uuid=str(uuid.uuid4()), items=sent)
    results = {r["txn_uuid"]: r for r in first["results"]}

    checks: list[tuple[str, bool, str]] = []
    running = before
    for item in items:  # time order: this is the order the server must apply
        result = results.get(item["txn_uuid"], {})
        if running >= item["price"]:
            ok = (
                result.get("status") == "ACCEPTED"
                and result.get("balance_after") == running - item["price"]
            )
            detail = f"status {result.get('status')}, saldo sesudah {result.get('balance_after')}, diharapkan {running - item['price']}"
            running -= item["price"]
            label = f"offline {item['price']} diterima"
        else:
            ok = (
                result.get("status") == "REJECTED"
                and result.get("reason") == "INSUFFICIENT_AT_SYNC"
                and result.get("shortfall_id") is not None
            )
            detail = f"status {result.get('status')}, alasan {result.get('reason')}, shortfall {result.get('shortfall_id')}"
            label = f"offline {item['price']} ditolak sebagai shortfall"
        checks.append((label, ok, detail))

    delta = {e["uid"]: e for e in first.get("member_cache_delta", [])}
    if uid in delta:
        after = delta[uid]["balance_snapshot"]
        checks.append(
            (
                "saldo akhir sesuai hasil sinkron",
                after == running,
                f"server {after}, diharapkan {running}",
            )
        )

    again = sync_batch(client, device, key, batch_uuid=str(uuid.uuid4()), items=sent)
    statuses = sorted({r["status"] for r in again["results"]})
    checks.append(
        (
            "kirim ulang batch tidak menggandakan",
            statuses == ["DUPLICATE"],
            f"status {statuses}",
        )
    )
    return checks


def run_pay(args: argparse.Namespace) -> int:
    key = _device_key()
    pin = os.environ.get("CARD_PIN", "").strip()
    if not pin:
        raise SystemExit(
            "ERROR: set CARD_PIN to the 4-digit card PIN for the pay scenario."
        )
    with httpx.Client(base_url=args.base_url, timeout=10) as client:
        response = pay_online(
            client,
            args.device,
            key,
            txn_uuid=args.txn_uuid or str(uuid.uuid4()),
            uid=args.uid.upper(),
            amount=args.amount,
            pin=pin,
        )
    _log(args.device, f"payment HTTP {response.status_code}: {response.text}")
    return 0 if response.status_code == 200 else 1


def run_offline(args: argparse.Namespace) -> int:
    key = _device_key()
    amounts = [int(part) for part in args.amounts.split(",") if part.strip()]
    try:
        with httpx.Client(base_url=args.base_url, timeout=10) as client:
            checks = offline_scenario(
                client,
                args.device,
                key,
                args.uid.upper(),
                amounts,
                reverse=not args.in_order,
            )
    except (RuntimeError, ValueError) as exc:
        _log(args.device, f"FAIL {exc}")
        return 1
    failed = 0
    for name, ok, detail in checks:
        _log(args.device, f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
        failed += 0 if ok else 1
    return 0 if failed == 0 else 1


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

    pay_p = sub.add_parser(
        "pay", help="one online payment through the cashier endpoint"
    )
    common(pay_p)
    pay_p.add_argument("--uid", required=True, help="card UID, hex")
    pay_p.add_argument("--amount", type=int, required=True, help="rupiah")
    pay_p.add_argument("--txn-uuid", default=None, help="reuse to test idempotency")
    pay_p.set_defaults(func=run_pay)

    off = sub.add_parser("offline", help="offline batch, shortfall and resend checks")
    common(off)
    off.add_argument(
        "--uid", required=True, help="card UID, hex; must be in the member cache"
    )
    off.add_argument(
        "--amounts", required=True, help="comma-separated rupiah, e.g. 3000,4000,9000"
    )
    off.add_argument(
        "--in-order",
        action="store_true",
        help="send the batch in time order (default sends reversed to test offline_ts ordering)",
    )
    off.set_defaults(func=run_offline)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
