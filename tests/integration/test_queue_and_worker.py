"""Event Queue（Redis Stream）と Event Worker（Redis → PostgreSQL）の結合テスト.

spec 1 design.md の Testing Strategy:
- Event Queue: publish / consume の結合テスト
- Worker: Redis → PostgreSQL 永続化の結合テスト
"""

import asyncio
from typing import Any
from urllib.parse import quote

import redis.asyncio as aioredis
from sqlalchemy import func, select

from honeywatch.collector.events import AttackEvent
from honeywatch.collector.handler import DEAD_LETTER_STREAM_KEY, STREAM_KEY, EventQueue
from honeywatch.db import session as db_session
from honeywatch.db.models import AttackEventModel
from honeywatch.tasks.workers import EventWorker


def _ssh_event(
    ip: str = "203.0.113.50", username: str = "root", password: str = "123456"
) -> AttackEvent:
    return AttackEvent(
        source_ip=ip,
        source_port=50000,
        destination_port=22,
        protocol="ssh",
        event_type="ssh_login_attempt",
        raw_data={"username": username, "password": password},
    )


async def _first(queue: EventQueue, consumer: str) -> tuple[str, AttackEvent]:
    async for item in queue.consume(consumer_name=consumer, block_ms=500):
        return item
    raise AssertionError("unreachable")


async def test_publish_consume_ack(redis_clean: str) -> None:
    queue = EventQueue(redis_url=redis_clean)
    await queue.connect()
    event = _ssh_event()

    await queue.publish(event)
    entry_id, got = await asyncio.wait_for(_first(queue, "c1"), timeout=5)
    await queue.ack(entry_id)

    assert got.id == event.id
    client = aioredis.from_url(redis_clean)
    pending = await client.xpending(STREAM_KEY, "honeywatch-workers")
    assert pending["pending"] == 0
    await client.aclose()
    await queue.close()


async def test_unacked_message_is_redelivered_after_restart(redis_clean: str) -> None:
    """ACK 前に Worker が落ちたメッセージは、同じ consumer 名で再起動すると再配信される."""
    event = _ssh_event()
    first = EventQueue(redis_url=redis_clean)
    await first.connect()
    await first.publish(event)
    entry_id, _ = await asyncio.wait_for(_first(first, "worker-1"), timeout=5)
    await first.close()  # ACK せずに終了（クラッシュ相当）

    restarted = EventQueue(redis_url=redis_clean)
    await restarted.connect()
    redelivered_id, got = await asyncio.wait_for(_first(restarted, "worker-1"), timeout=5)

    assert redelivered_id == entry_id
    assert got.id == event.id
    await restarted.close()


async def test_unparseable_message_goes_to_dead_letter(redis_clean: str) -> None:
    queue = EventQueue(redis_url=redis_clean)
    await queue.connect()
    client = aioredis.from_url(redis_clean, decode_responses=True)
    await client.xadd(STREAM_KEY, {"event_json": "{broken"})
    await queue.publish(_ssh_event())

    entry_id, _ = await asyncio.wait_for(_first(queue, "c1"), timeout=5)
    await queue.ack(entry_id)

    dead = await client.xrange(DEAD_LETTER_STREAM_KEY)
    assert len(dead) == 1
    assert "{broken" in dead[0][1]["original_fields"]
    assert dead[0][1]["reason"].startswith("parse_error")
    pending = await client.xpending(STREAM_KEY, "honeywatch-workers")
    assert pending["pending"] == 0
    await client.aclose()
    await queue.close()


async def _count_rows() -> int:
    async for s in db_session.get_session():
        result = await s.execute(select(func.count(AttackEventModel.id)))
        return int(result.scalar_one())
    return 0


async def test_worker_persists_and_classifies(
    db: None, redis_clean: str, container_settings: Any
) -> None:
    """Honeypot が投入したイベントを Worker が分類して PostgreSQL に保存し、ACK する."""
    queue = EventQueue(redis_url=redis_clean)
    await queue.connect()
    for _ in range(6):  # brute_force の閾値（5回）を超える
        # 弱い認証情報の一覧に無い値にして credential_attack に当たらないようにする
        await queue.publish(_ssh_event(username="nobody-special", password="x9-Unlisted"))

    worker = EventWorker(consumer_name="it-worker")
    task = asyncio.create_task(worker.start())
    try:
        for _ in range(100):
            if await _count_rows() == 6:
                break
            await asyncio.sleep(0.1)
        assert await _count_rows() == 6

        async for s in db_session.get_session():
            rows = (await s.execute(select(AttackEventModel))).scalars().all()
        assert {r.protocol for r in rows} == {"ssh"}
        assert all(r.attack_type is not None and r.severity is not None for r in rows)
        assert "brute_force" in {r.attack_type for r in rows}

        client = aioredis.from_url(redis_clean)
        pending = await client.xpending(STREAM_KEY, "honeywatch-workers")
        assert pending["pending"] == 0
        await client.aclose()
    finally:
        await worker.stop()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await queue.close()


async def test_worker_acks_already_saved_event(
    db: None, redis_clean: str, container_settings: Any
) -> None:
    """保存済みイベントが再配信されても（主キー重複）、保存済みとして ACK し二重登録しない."""
    queue = EventQueue(redis_url=redis_clean)
    await queue.connect()
    event = _ssh_event()
    await queue.publish(event)
    entry_id, got = await asyncio.wait_for(_first(queue, "dup-worker"), timeout=5)

    worker = EventWorker(consumer_name="dup-worker")
    worker._event_queue = queue
    worker._db_retry_delay = 0.01
    await worker._process_event(entry_id, got)  # 1回目: 保存 + ACK
    await worker._process_event(entry_id, got)  # 2回目: 主キー重複 → 保存済みとして ACK

    assert await _count_rows() == 1
    await queue.close()


async def _deliver(client: aioredis.Redis, count: int) -> list[str]:
    """consumer "c1" に新着を count 件配信し、エントリ ID を返す（ACK はしない）."""
    results = await client.xreadgroup(
        groupname="honeywatch-workers",
        consumername="c1",
        streams={STREAM_KEY: ">"},
        count=count,
    )
    return [entry_id for _stream, messages in results for entry_id, _data in messages]


async def test_trim_removes_only_acknowledged_entries(redis_clean: str) -> None:
    """ACK 済みのエントリだけを削除し、未 ACK・未配信のエントリは残す（セキュリティ精査 H1）."""
    queue = EventQueue(redis_url=redis_clean)
    await queue.connect()
    ids = [await queue.publish(_ssh_event(ip=f"203.0.113.{i}")) for i in range(1, 6)]
    client = aioredis.from_url(redis_clean, decode_responses=True)

    # 5 件中 3 件を配信し、先頭の 2 件だけ ACK する（3 件目は未 ACK、4〜5 件目は未配信）
    delivered = await _deliver(client, 3)
    assert delivered == ids[:3]
    await queue.ack(ids[0])
    await queue.ack(ids[1])

    removed = await queue.trim_acknowledged()

    assert removed == 2
    remaining = [entry_id for entry_id, _ in await client.xrange(STREAM_KEY)]
    assert remaining == ids[2:]
    await client.aclose()
    await queue.close()


async def test_trim_removes_everything_when_all_acknowledged(redis_clean: str) -> None:
    queue = EventQueue(redis_url=redis_clean)
    await queue.connect()
    ids = [await queue.publish(_ssh_event(ip=f"203.0.113.{i}")) for i in range(1, 4)]
    client = aioredis.from_url(redis_clean, decode_responses=True)
    await _deliver(client, 3)
    for entry_id in ids:
        await queue.ack(entry_id)

    assert await queue.trim_acknowledged() == 3
    assert await client.xlen(STREAM_KEY) == 0
    await client.aclose()
    await queue.close()


async def test_trim_keeps_undelivered_entries(redis_clean: str) -> None:
    """Worker が止まっていて 1 件も配信していないときは何も削除しない."""
    queue = EventQueue(redis_url=redis_clean)
    await queue.connect()
    for i in range(1, 4):
        await queue.publish(_ssh_event(ip=f"203.0.113.{i}"))

    assert await queue.trim_acknowledged() == 0
    client = aioredis.from_url(redis_clean, decode_responses=True)
    assert await client.xlen(STREAM_KEY) == 3
    await client.aclose()
    await queue.close()


async def test_publish_with_redis_password(redis_clean: str) -> None:
    """Redis にパスワード（requirepass）を設定しても、URL にパスワードを含めれば接続できる（H2）."""
    client = aioredis.from_url(redis_clean, decode_responses=True)
    await client.config_set("requirepass", "s3cr3t/with:chars")
    try:
        host_port_db = redis_clean.removeprefix("redis://")
        url = f"redis://:{quote('s3cr3t/with:chars', safe='')}@{host_port_db}"
        queue = EventQueue(redis_url=url)
        await queue.connect()
        await queue.publish(_ssh_event())
        await queue.close()

        # パスワードなしでは拒否される
        no_auth = EventQueue(redis_url=redis_clean)
        no_auth._max_retries = 1
        try:
            await no_auth.publish(_ssh_event())
            raise AssertionError("パスワードなしで投入できてしまった")
        except ConnectionError:
            pass
    finally:
        authed = aioredis.from_url(
            redis_clean.replace("redis://", "redis://:s3cr3t%2Fwith%3Achars@"),
            decode_responses=True,
        )
        await authed.config_set("requirepass", "")
        await authed.aclose()
        await client.aclose()
