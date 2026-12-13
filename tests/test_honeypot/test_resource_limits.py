"""Honeypot の大量アクセス対策のテスト（セキュリティ精査 M1）.

- メモリバッファの合計サイズの上限
- HTTP の本文読み込みの同時実行数とタイムアウト
- SSH の同時接続数の上限
"""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import web
from aiohttp.streams import StreamReader
from aiohttp.test_utils import make_mocked_request
from multidict import CIMultiDict

from honeywatch.collector.events import AttackEvent
from honeywatch.collector.handler import EventQueue
from honeywatch.honeypot import base as base_module
from honeywatch.honeypot import http as http_module
from honeywatch.honeypot import ssh as ssh_module
from honeywatch.honeypot.http import HTTPHoneypot
from honeywatch.honeypot.ssh import SSHHoneypot, SSHHoneypotServer


def _event(body: str = "") -> AttackEvent:
    return AttackEvent(
        source_ip="203.0.113.7",
        source_port=40000,
        destination_port=8080,
        protocol="http",
        event_type="http_request",
        raw_data={"body_preview": body},
    )


def _failing_honeypot() -> HTTPHoneypot:
    queue = MagicMock(spec=EventQueue)
    queue.publish = AsyncMock(side_effect=ConnectionError("redis down"))
    return HTTPHoneypot(queue)


# --- メモリバッファ ---


async def test_buffer_drops_oldest_when_byte_limit_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    size = len(_event("x" * 1000).to_json_str().encode())
    # 2 件分ちょうどしか入らない上限にする
    monkeypatch.setattr(base_module, "MAX_BUFFER_BYTES", size * 2)
    honeypot = _failing_honeypot()
    events = [_event("x" * 1000) for _ in range(3)]

    for event in events:
        honeypot._append_to_buffer(event)

    assert [e.id for e in honeypot._buffer] == [events[1].id, events[2].id]
    assert honeypot._buffer_bytes == size * 2


async def test_buffer_drops_oldest_when_count_limit_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base_module, "MAX_BUFFER_SIZE", 2)
    honeypot = _failing_honeypot()
    events = [_event() for _ in range(3)]

    for event in events:
        honeypot._append_to_buffer(event)

    assert [e.id for e in honeypot._buffer] == [events[1].id, events[2].id]


async def test_flush_keeps_byte_count_consistent() -> None:
    queue = MagicMock(spec=EventQueue)
    queue.publish = AsyncMock(return_value="1-0")
    honeypot = HTTPHoneypot(queue)
    honeypot._append_to_buffer(_event("a"))
    honeypot._append_to_buffer(_event("b"))

    await honeypot._flush_buffer()

    assert len(honeypot._buffer) == 0
    assert honeypot._buffer_bytes == 0
    assert len(honeypot._buffer_sizes) == 0


# --- HTTP の本文読み込み ---


def _request(body: bytes | None, eof: bool = True) -> web.Request:
    headers = CIMultiDict({"User-Agent": "pytest-agent"})
    payload: Any = None
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        payload = StreamReader(MagicMock(), limit=2**16, loop=asyncio.get_running_loop())
        payload.feed_data(body)
        if eof:
            payload.feed_eof()
    transport = MagicMock()
    transport.get_extra_info.return_value = ("203.0.113.7", 40000)
    return make_mocked_request(
        "POST", "/wp-login.php", headers=headers, payload=payload, transport=transport
    )


async def test_body_is_skipped_when_all_read_slots_are_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同時読み込み数の上限に達しているときは、本文を読まずに記録を続ける."""
    queue = MagicMock(spec=EventQueue)
    queue.publish = AsyncMock(return_value="1-0")
    honeypot = HTTPHoneypot(queue)
    honeypot._body_read_slots = asyncio.Semaphore(1)
    await honeypot._body_read_slots.acquire()  # 枠をすべて使用中にする

    await honeypot._handle_request(_request(b"cmd=;id"))

    event: AttackEvent = queue.publish.await_args.args[0]
    assert event.raw_data["body_preview"] is None


async def test_body_read_times_out_for_slow_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """本文を送り終えないクライアントは BODY_READ_TIMEOUT で打ち切り、枠を返す."""
    monkeypatch.setattr(http_module, "BODY_READ_TIMEOUT", 0.05)
    queue = MagicMock(spec=EventQueue)
    queue.publish = AsyncMock(return_value="1-0")
    honeypot = HTTPHoneypot(queue)

    body = await honeypot._read_body_limited(_request(b"partial", eof=False))

    assert body == b""
    assert not honeypot._body_read_slots.locked()


async def test_body_is_read_normally_within_limits() -> None:
    queue = MagicMock(spec=EventQueue)
    queue.publish = AsyncMock(return_value="1-0")
    honeypot = HTTPHoneypot(queue)

    body = await honeypot._read_body_limited(_request(b"cmd=;id"))

    assert body == b"cmd=;id"


# --- SSH の同時接続数 ---


def _conn() -> MagicMock:
    conn = MagicMock()
    conn.get_extra_info.side_effect = lambda key, default=None: (
        ("203.0.113.7", 40000) if key == "peername" else default
    )
    return conn


async def test_ssh_rejects_connections_over_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ssh_module, "MAX_CONCURRENT_CONNECTIONS", 2)
    queue = MagicMock(spec=EventQueue)
    queue.publish = AsyncMock(return_value="1-0")
    honeypot = SSHHoneypot(queue)
    honeypot.emit_event = AsyncMock()  # type: ignore[method-assign]

    servers = [SSHHoneypotServer(honeypot) for _ in range(3)]
    conns = [_conn() for _ in range(3)]
    for server, conn in zip(servers, conns, strict=True):
        server.connection_made(conn)

    # 3 本目は上限超過で切断され、数えられない
    conns[2].abort.assert_called_once()
    conns[0].abort.assert_not_called()
    assert honeypot._active_connections == 2

    # 拒否した接続の切断は記録せず、数も減らさない
    servers[2].connection_lost(None)
    assert honeypot._active_connections == 2
    honeypot.emit_event.assert_not_called()

    # 受け付けた接続が切れると枠が空き、次の接続を受け付ける
    servers[0].connection_lost(None)
    await asyncio.sleep(0)
    assert honeypot._active_connections == 1
    extra = _conn()
    SSHHoneypotServer(honeypot).connection_made(extra)
    extra.abort.assert_not_called()
