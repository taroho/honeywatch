"""EventWorker の DB 保存失敗時の扱いのテスト.

- 制約違反（IntegrityError）はリトライしない
- 同じ ID が保存済みなら（保存後に ACK だけ失敗して再配信されたケース）ACK する
- それ以外の制約違反は Dead Letter Stream に送る
"""

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import IntegrityError

import honeywatch.tasks.workers as workers
from honeywatch.collector.events import AttackEvent
from honeywatch.detection.classifier import ClassificationResult


def _event() -> AttackEvent:
    return AttackEvent(
        source_ip="203.0.113.9",
        source_port=50000,
        destination_port=22,
        protocol="ssh",
        event_type="ssh_login_attempt",
    )


def _worker() -> workers.EventWorker:
    worker = workers.EventWorker()
    worker._event_queue = MagicMock()
    worker._event_queue.ack = AsyncMock()
    worker._event_queue.dead_letter = AsyncMock()
    worker._classify_event = AsyncMock(  # type: ignore[method-assign]
        return_value=ClassificationResult(attack_type="brute_force", severity="LOW")
    )
    return worker


def _session_factory(*, commit_error: Exception | None, existing_id: Any) -> Any:
    """get_session の差し替え。commit で例外を出し、存在確認の SELECT に existing_id を返す."""

    async def _get_session() -> AsyncIterator[Any]:
        session = MagicMock()
        session.commit = AsyncMock(side_effect=commit_error)
        result = MagicMock()
        result.scalar_one_or_none.return_value = existing_id
        session.execute = AsyncMock(return_value=result)
        yield session

    return _get_session


def _integrity_error() -> IntegrityError:
    return IntegrityError("INSERT ...", {}, Exception("duplicate key value"))


async def test_duplicate_event_is_acked_without_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _worker()
    event = _event()
    monkeypatch.setattr(
        workers,
        "get_session",
        _session_factory(commit_error=_integrity_error(), existing_id=event.id),
    )
    sleep = AsyncMock()

    with patch.object(workers.asyncio, "sleep", sleep):
        await worker._process_event("5-0", event)

    sleep.assert_not_awaited()
    worker._event_queue.ack.assert_awaited_once_with("5-0")
    worker._event_queue.dead_letter.assert_not_awaited()


async def test_other_integrity_error_goes_to_dead_letter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = _worker()
    event = _event()
    monkeypatch.setattr(
        workers,
        "get_session",
        _session_factory(commit_error=_integrity_error(), existing_id=None),
    )
    sleep = AsyncMock()

    with patch.object(workers.asyncio, "sleep", sleep):
        await worker._process_event("6-0", event)

    sleep.assert_not_awaited()
    worker._event_queue.ack.assert_not_awaited()
    worker._event_queue.dead_letter.assert_awaited_once()
    args, kwargs = worker._event_queue.dead_letter.await_args
    assert args[0] == "6-0"
    assert AttackEvent.from_json_str(args[1]["event_json"]).id == event.id
    assert kwargs["reason"].startswith("integrity_error")


async def test_connection_error_is_retried_and_left_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """接続エラーはリトライし、上限を超えたら ACK せずペンディングに残す."""
    worker = _worker()
    worker._db_max_retries = 3
    monkeypatch.setattr(
        workers,
        "get_session",
        _session_factory(commit_error=OSError("db down"), existing_id=None),
    )
    sleep = AsyncMock()

    with patch.object(workers.asyncio, "sleep", sleep):
        await worker._process_event("7-0", _event())

    assert sleep.await_count == 2
    worker._event_queue.ack.assert_not_awaited()
    worker._event_queue.dead_letter.assert_not_awaited()
