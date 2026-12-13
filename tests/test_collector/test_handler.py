"""EventQueue.consume のペンディング再処理のテスト.

未 ACK のまま残ったメッセージ（PEL）が、consume 開始時に ID "0" から
読み直されて再処理されることを検証する。
"""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

from honeywatch.collector.events import AttackEvent
from honeywatch.collector.handler import EventQueue

_STREAM = "honeywatch:events"


def _event(source_ip: str) -> AttackEvent:
    return AttackEvent(
        source_ip=source_ip,
        source_port=40000,
        destination_port=22,
        protocol="ssh",
        event_type="ssh_login_attempt",
    )


def _queue(xreadgroup_results: list[Any]) -> tuple[EventQueue, MagicMock]:
    queue = EventQueue(redis_url="redis://unused")
    redis = MagicMock()
    redis.xreadgroup = AsyncMock(side_effect=xreadgroup_results)
    redis.xack = AsyncMock()
    queue._redis = redis
    return queue, redis


async def _collect(queue: EventQueue, n: int) -> list[tuple[str, AttackEvent]]:
    got: list[tuple[str, AttackEvent]] = []
    async for item in queue.consume(consumer_name="worker-1", block_ms=5000):
        got.append(item)
        if len(got) == n:
            break
    return got


async def test_pending_messages_are_reprocessed_before_new_ones() -> None:
    pending = _event("203.0.113.1")
    new = _event("203.0.113.2")
    queue, redis = _queue(
        [
            # 1. ペンディング読み直し（1件は Stream から削除済み）
            [[_STREAM, [("1-0", {"event_json": pending.to_json_str()}), ("2-0", None)]]],
            # 2. ペンディング読み切り
            [[_STREAM, []]],
            # 3. 新着
            [[_STREAM, [("3-0", {"event_json": new.to_json_str()})]]],
        ]
    )

    got = await _collect(queue, 2)

    assert [(entry_id, ev.source_ip) for entry_id, ev in got] == [
        ("1-0", "203.0.113.1"),
        ("3-0", "203.0.113.2"),
    ]
    read_ids = [c.kwargs["streams"][_STREAM] for c in redis.xreadgroup.await_args_list]
    blocks = [c.kwargs["block"] for c in redis.xreadgroup.await_args_list]
    assert read_ids == ["0", "2-0", ">"]
    assert blocks == [None, None, 5000]
    # 削除済みエントリは ACK して PEL から外す
    redis.xack.assert_awaited_once_with(_STREAM, "honeywatch-workers", "2-0")


async def test_no_pending_switches_to_new_messages() -> None:
    new = _event("198.51.100.7")
    queue, redis = _queue(
        [
            [[_STREAM, []]],
            [[_STREAM, [("5-0", {"event_json": new.to_json_str()})]]],
        ]
    )

    got = await _collect(queue, 1)

    assert got[0][0] == "5-0"
    read_ids = [c.kwargs["streams"][_STREAM] for c in redis.xreadgroup.await_args_list]
    assert read_ids == ["0", ">"]


async def test_pending_is_rescanned_periodically(monkeypatch: Any) -> None:
    """新着の読み取り中も一定間隔ごとにペンディングを読み直す（DB 復旧後の再処理）."""
    import honeywatch.collector.handler as handler

    fresh = _event("192.0.2.10")
    retried = _event("192.0.2.20")
    queue, redis = _queue(
        [
            [[_STREAM, []]],  # 起動時のペンディング読み直し: 空
            [[_STREAM, [("7-0", {"event_json": fresh.to_json_str()})]]],  # 新着
            [[_STREAM, [("6-0", {"event_json": retried.to_json_str()})]]],  # 再スキャン
        ]
    )
    # 呼び出し順: 初期化 / 読み切り時 / 1回目の判定(10秒後) / 2回目の判定(100秒後)
    clock = iter([0.0, 0.0, 10.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(handler.time, "monotonic", lambda: next(clock))

    got = await _collect(queue, 2)

    assert [entry_id for entry_id, _ in got] == ["7-0", "6-0"]
    read_ids = [c.kwargs["streams"][_STREAM] for c in redis.xreadgroup.await_args_list]
    assert read_ids == ["0", ">", "0"]


async def test_unparseable_message_goes_to_dead_letter() -> None:
    """パースできないメッセージは Dead Letter Stream に退避してから ACK する."""
    from honeywatch.collector.handler import DEAD_LETTER_STREAM_KEY

    ok = _event("192.0.2.30")
    queue, redis = _queue(
        [
            [[_STREAM, [("1-0", {"event_json": "{not json"})]]],
            [[_STREAM, []]],
            [[_STREAM, [("2-0", {"event_json": ok.to_json_str()})]]],
        ]
    )
    redis.xadd = AsyncMock()

    got = await _collect(queue, 1)

    assert got[0][0] == "2-0"
    redis.xadd.assert_awaited_once()
    args, kwargs = redis.xadd.await_args
    assert args[0] == DEAD_LETTER_STREAM_KEY
    assert args[1]["original_entry_id"] == "1-0"
    assert "{not json" in args[1]["original_fields"]
    assert args[1]["reason"].startswith("parse_error")
    assert kwargs["maxlen"] == 10000
    redis.xack.assert_awaited_once_with(_STREAM, "honeywatch-workers", "1-0")


async def test_dead_letter_still_acks_when_xadd_fails() -> None:
    """退避に失敗しても ACK する（同じメッセージを無限に再配信しないため）."""
    queue, redis = _queue([])
    redis.xadd = AsyncMock(side_effect=OSError("redis down"))

    await queue.dead_letter("9-0", {"event_json": "x"}, reason="test")

    redis.xack.assert_awaited_once_with(_STREAM, "honeywatch-workers", "9-0")


async def test_publish_raises_connection_error_immediately_on_redis_oom() -> None:
    """Redis がメモリ上限で書き込みを拒否したら、リトライせず ConnectionError にする（H1）.

    Honeypot は ConnectionError を受けてイベントをメモリバッファに退避する。
    """
    import pytest
    import redis.asyncio as aioredis

    queue = EventQueue(redis_url="redis://unused")
    redis = MagicMock()
    redis.xadd = AsyncMock(
        side_effect=aioredis.ResponseError(
            "OOM command not allowed when used memory > 'maxmemory'."
        )
    )
    queue._redis = redis

    with pytest.raises(ConnectionError):
        await queue.publish(_event("203.0.113.9"))
    redis.xadd.assert_awaited_once()


async def test_trim_failure_does_not_stop_consumption() -> None:
    """処理済みエントリの削除に失敗しても、イベントの消費は続く（H1）."""
    new = _event("203.0.113.3")
    queue, redis = _queue(
        [
            [[_STREAM, []]],  # ペンディングなし → 削除を試みる
            [[_STREAM, [("5-0", {"event_json": new.to_json_str()})]]],
        ]
    )
    redis.xinfo_groups = AsyncMock(side_effect=RuntimeError("boom"))

    got = await _collect(queue, 1)

    assert [entry_id for entry_id, _ in got] == ["5-0"]
    redis.xinfo_groups.assert_awaited_once()
