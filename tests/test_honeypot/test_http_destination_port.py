"""HTTP Honeypot が、受けた待ち受けポートごとに宛先ポートを記録するテスト（修正 spec 2.03）.

以前はホストの 80 と 8080 をどちらもコンテナの 8080 に転送していたため、80 宛ても
8080 として記録され、port_scan の「異なるポート 3 つ」に届かなかった。
"""

import asyncio
import contextlib
import socket
from unittest.mock import AsyncMock, MagicMock

from aiohttp import ClientSession
from aiohttp.test_utils import make_mocked_request
from multidict import CIMultiDict

from honeywatch.collector.events import AttackEvent
from honeywatch.collector.handler import EventQueue
from honeywatch.honeypot.http import HTTPHoneypot


def _honeypot(listeners: dict[int, int]) -> tuple[HTTPHoneypot, AsyncMock]:
    queue = MagicMock(spec=EventQueue)
    queue.publish = AsyncMock(return_value="1-0")
    honeypot = HTTPHoneypot(queue)
    honeypot._host = "127.0.0.1"
    honeypot._listeners = listeners
    honeypot._port = next(iter(listeners))
    honeypot._reported_port = listeners[honeypot._port]
    return honeypot, queue.publish


def _request_on(local_port: int) -> object:
    transport = MagicMock()
    transport.get_extra_info.side_effect = lambda key, default=None: {
        "peername": ("203.0.113.7", 50000),
        "sockname": ("172.18.0.5", local_port),
    }.get(key, default)
    return make_mocked_request(
        "GET", "/", headers=CIMultiDict({"User-Agent": "pytest"}), transport=transport
    )


async def test_destination_port_follows_the_listener() -> None:
    honeypot, publish = _honeypot({8080: 8080, 8081: 80})

    await honeypot._handle_request(_request_on(8081))  # type: ignore[arg-type]
    await honeypot._handle_request(_request_on(8080))  # type: ignore[arg-type]

    ports = [call.args[0].destination_port for call in publish.await_args_list]
    assert ports == [80, 8080]


async def test_unknown_listener_falls_back_to_main_public_port() -> None:
    honeypot, publish = _honeypot({8080: 8080, 8081: 80})

    await honeypot._handle_request(_request_on(9999))  # type: ignore[arg-type]

    event: AttackEvent = publish.await_args.args[0]
    assert event.destination_port == 8080


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


async def test_real_server_listens_on_both_ports_and_records_each() -> None:
    """実際に 2 つのポートで待ち受け、それぞれの公開ポートで記録する."""
    main, alt = _free_port(), _free_port()
    honeypot, publish = _honeypot({main: 8080, alt: 80})
    task = asyncio.create_task(honeypot.start())
    try:
        for _ in range(50):
            if len(honeypot._sites) == 2:
                break
            await asyncio.sleep(0.05)
        async with ClientSession() as session:
            for port in (alt, main):
                async with session.get(f"http://127.0.0.1:{port}/.env") as res:
                    assert res.status == 404
    finally:
        await honeypot.stop()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    ports = [call.args[0].destination_port for call in publish.await_args_list]
    assert ports == [80, 8080]
