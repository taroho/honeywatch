"""イベントキュー（Redis Stream）ハンドラー.

Honeypot からのイベントを Redis Stream に投入し、
Worker が Consumer Group で消費するための機能を提供する。
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import redis.asyncio as aioredis

from honeywatch.collector.events import AttackEvent
from honeywatch.core.config import get_settings
from honeywatch.core.logging import get_logger

logger = get_logger(__name__)

# Redis Stream / Consumer Group の定数
STREAM_KEY = "honeywatch:events"
CONSUMER_GROUP = "honeywatch-workers"
# 処理できないメッセージの退避先（Dead Letter Stream）と保持上限（概算）
DEAD_LETTER_STREAM_KEY = "honeywatch:events:dead"
DEAD_LETTER_MAXLEN = 10000
# 未 ACK（ペンディング）メッセージを定期的に読み直す間隔（秒）
PENDING_RESCAN_INTERVAL = 60.0


class EventQueue:
    """Redis Stream ベースのイベントキュー.

    Honeypot がイベントを publish し、Worker が consume する。
    Redis 接続断時はリトライを行う。
    """

    def __init__(
        self,
        redis_url: str | None = None,
        stream_key: str = STREAM_KEY,
        consumer_group: str = CONSUMER_GROUP,
    ) -> None:
        """EventQueue を初期化する.

        Args:
            redis_url: Redis 接続 URL。None の場合は設定から取得。
            stream_key: Redis Stream のキー名。
            consumer_group: Consumer Group 名。
        """
        if redis_url is None:
            settings = get_settings()
            redis_url = settings.redis.url

        self._redis_url = redis_url
        self._stream_key = stream_key
        self._consumer_group = consumer_group
        self._redis: aioredis.Redis | None = None
        self._max_retries = 5
        self._retry_delay = 1.0  # 秒

    async def connect(self) -> None:
        """Redis に接続する."""
        self._redis = aioredis.from_url(
            self._redis_url,
            decode_responses=True,
        )
        await self._ensure_consumer_group()
        # URL にはパスワードが含まれ得るため、ログには出さない
        logger.info("event_queue.connected", stream=self._stream_key)

    async def close(self) -> None:
        """Redis 接続を閉じる."""
        if self._redis is not None:
            await self._redis.close()
            self._redis = None
            logger.info("event_queue.closed")

    async def _ensure_consumer_group(self) -> None:
        """Consumer Group が存在しない場合に作成する.

        Stream が存在しない場合は mkstream=True で自動作成する。
        """
        assert self._redis is not None  # noqa: S101
        try:
            await self._redis.xgroup_create(
                self._stream_key,
                self._consumer_group,
                id="0",
                mkstream=True,
            )
            logger.info(
                "event_queue.consumer_group_created",
                group=self._consumer_group,
            )
        except aioredis.ResponseError as e:
            # BUSYGROUP: Consumer Group already exists（正常）
            if "BUSYGROUP" in str(e):
                logger.debug(
                    "event_queue.consumer_group_exists",
                    group=self._consumer_group,
                )
            else:
                raise

    async def publish(self, event: AttackEvent) -> str:
        """イベントを Redis Stream に投入する.

        Args:
            event: 投入する攻撃イベント

        Returns:
            Redis Stream エントリ ID

        Raises:
            ConnectionError: Redis 接続に失敗した場合（リトライ後も）
        """
        for attempt in range(self._max_retries):
            try:
                if self._redis is None:
                    await self.connect()
                assert self._redis is not None  # noqa: S101

                entry_id: str = await self._redis.xadd(
                    self._stream_key,
                    {"event_json": event.to_json_str()},
                )
                logger.debug(
                    "event_queue.published",
                    event_id=str(event.id),
                    entry_id=entry_id,
                )
                return entry_id

            except aioredis.ResponseError as e:
                # Redis がメモリ上限（maxmemory、noeviction）に達して書き込みを
                # 拒否した場合。リトライしても空かないため、すぐに ConnectionError として
                # 呼び出し側（Honeypot のメモリバッファ）に退避させる（セキュリティ精査 H1）。
                if str(e).startswith("OOM"):
                    logger.warning("event_queue.publish_oom", error=str(e))
                    raise ConnectionError("Redis のメモリが上限に達しています") from e
                raise

            except (aioredis.ConnectionError, OSError) as e:
                logger.warning(
                    "event_queue.publish_retry",
                    attempt=attempt + 1,
                    error=str(e),
                )
                self._redis = None
                if attempt < self._max_retries - 1:
                    await asyncio.sleep(self._retry_delay * (attempt + 1))
                else:
                    raise ConnectionError(
                        f"Redis 接続に失敗しました（{self._max_retries}回リトライ後）"
                    ) from e

        # ここには到達しないが、型チェック用
        raise ConnectionError("Redis 接続に失敗しました")  # pragma: no cover

    async def consume(
        self,
        consumer_name: str = "worker-1",
        batch_size: int = 10,
        block_ms: int = 5000,
        pending_rescan_interval: float = PENDING_RESCAN_INTERVAL,
    ) -> AsyncIterator[tuple[str, AttackEvent]]:
        """Redis Stream からイベントを Consumer Group で消費する.

        XREADGROUP を使用し、未処理のイベントを読み取る。
        処理後に ACK を呼び出すのは呼び出し側の責任。

        起動直後と Redis 再接続後は、まずこの Consumer に配信済みで未 ACK の
        ペンディングメッセージ（PEL）を ID "0" から読み直して再処理し、
        読み切ってから新着（">"）の読み取りに切り替える。さらに新着の読み取り中も
        pending_rescan_interval 秒ごとにペンディングを読み直す。これにより、
        DB 障害でリトライ上限を超えたイベントは DB 復旧後に（Worker の再起動なしで）、
        処理途中で Worker が停止したイベントは再起動後に DB へ保存される。

        Args:
            consumer_name: Consumer 名（Worker インスタンスの識別子）
            batch_size: 1回の読み取りで取得する最大件数
            block_ms: 新しいメッセージを待つ最大ミリ秒数
            pending_rescan_interval: ペンディングを読み直す間隔（秒）

        Yields:
            (entry_id, AttackEvent) のタプル
        """
        # 読み取り位置。"0" 以降の ID はペンディング（未 ACK）の読み直し、
        # ">" は新着メッセージの読み取りを意味する。
        read_id = "0"
        last_pending_scan = time.monotonic()

        while True:
            try:
                if self._redis is None:
                    await self.connect()
                assert self._redis is not None  # noqa: S101

                # 一定間隔ごとにペンディングの読み直しへ戻る
                if (
                    read_id == ">"
                    and time.monotonic() - last_pending_scan >= pending_rescan_interval
                ):
                    read_id = "0"

                reading_pending = read_id != ">"
                try:
                    results = await self._redis.xreadgroup(
                        groupname=self._consumer_group,
                        consumername=consumer_name,
                        streams={self._stream_key: read_id},
                        count=batch_size,
                        # ペンディングの読み直しはブロックしない
                        block=None if reading_pending else block_ms,
                    )
                except aioredis.ResponseError as e:
                    # NOGROUP: Redis 再起動やデータ入れ替えで Consumer Group が
                    # 消失した場合に発生する。グループを再作成してループを継続し、
                    # Worker が静かに停止する（イベントが DB に保存されない）のを防ぐ。
                    if "NOGROUP" in str(e):
                        logger.warning(
                            "event_queue.consumer_group_missing",
                            group=self._consumer_group,
                            error=str(e),
                        )
                        await self._ensure_consumer_group()
                        read_id = "0"
                        continue
                    raise

                if reading_pending:
                    messages_count = sum(len(messages) for _s, messages in results or [])
                    if messages_count == 0:
                        # ペンディングを読み切ったので新着の読み取りへ切り替える
                        logger.info("event_queue.pending_drained", consumer=consumer_name)
                        read_id = ">"
                        last_pending_scan = time.monotonic()
                        # 処理済みのエントリを Stream から削除する（起動時と定期読み直しのたび）
                        await self._trim_acknowledged_safely()
                        continue

                if not results:
                    continue

                for _stream_name, messages in results:
                    for entry_id, data in messages:
                        if reading_pending:
                            # 次回はこのエントリより後のペンディングを読む
                            read_id = entry_id
                        if not data:
                            # Stream から削除済み（XTRIM 等）のペンディングエントリ。
                            # 本体が無く再処理できないため ACK して PEL から外す。
                            logger.warning(
                                "event_queue.pending_entry_deleted",
                                entry_id=entry_id,
                            )
                            await self.ack(entry_id)
                            continue
                        try:
                            event = AttackEvent.from_json_str(data["event_json"])
                            yield entry_id, event
                        except Exception as e:
                            # パースエラー: ログに記録し、Dead Letter Stream に退避して ACK
                            logger.error(
                                "event_queue.parse_error",
                                entry_id=entry_id,
                                error=str(e),
                            )
                            await self.dead_letter(entry_id, dict(data), reason=f"parse_error: {e}")

            except (aioredis.ConnectionError, OSError) as e:
                logger.warning(
                    "event_queue.consume_reconnect",
                    error=str(e),
                )
                self._redis = None
                # 接続断の間に配信済み・未 ACK になったメッセージを読み直す
                read_id = "0"
                await asyncio.sleep(self._retry_delay)

    async def trim_acknowledged(self) -> int:
        """処理済み（ACK 済み）のエントリを Stream から削除する.

        XADD では件数の上限を付けず、処理済みのエントリだけを削除して Stream の
        肥大化（Redis のメモリ枯渇）を防ぐ（セキュリティ精査 H1）。未処理の
        エントリ（未配信・未 ACK）は残すため、Worker が止まっていてもイベントは
        失われない。

        削除の境界は次のとおり（XTRIM MINID で境界より古い ID を削除する）。
        - 未 ACK のエントリがある場合: 未 ACK のうち最も古い ID
        - 無い場合: 最後に配信した ID の直後

        Consumer Group が 1 つだけである前提。

        Returns:
            削除したエントリ数
        """
        if self._redis is None:
            await self.connect()
        assert self._redis is not None  # noqa: S101

        groups = await self._redis.xinfo_groups(self._stream_key)
        group = next((g for g in groups if g.get("name") == self._consumer_group), None)
        if group is None:
            return 0
        last_delivered = str(group.get("last-delivered-id", "0-0"))
        if last_delivered == "0-0":
            return 0

        if int(group.get("pending", 0)) > 0:
            summary = await self._redis.xpending(self._stream_key, self._consumer_group)
            min_id = summary.get("min")
            if not min_id:
                return 0
        else:
            ms, seq = last_delivered.split("-")
            min_id = f"{ms}-{int(seq) + 1}"

        removed: int = await self._redis.xtrim(self._stream_key, minid=min_id, approximate=False)
        if removed:
            logger.info("event_queue.trimmed", removed=removed, min_id=min_id)
        return removed

    async def _trim_acknowledged_safely(self) -> None:
        """trim_acknowledged を呼び、失敗してもイベントの消費は止めない."""
        try:
            await self.trim_acknowledged()
        except (aioredis.ConnectionError, OSError):
            raise
        except Exception as e:  # noqa: BLE001 — 削除の失敗で Worker を止めない
            logger.warning("event_queue.trim_failed", error=str(e))

    async def dead_letter(
        self,
        entry_id: str,
        fields: dict[str, str],
        reason: str,
    ) -> None:
        """処理できないメッセージを Dead Letter Stream に退避して ACK する.

        退避先は ``honeywatch:events:dead``（概算で最新 DEAD_LETTER_MAXLEN 件を保持）。
        元のフィールド・元のエントリ ID・理由・退避時刻を記録する。退避に失敗しても
        ACK は行う（同じメッセージを無限に再配信させないため）。

        Args:
            entry_id: 元の Redis Stream エントリ ID
            fields: 元のメッセージのフィールド
            reason: 退避理由
        """
        if self._redis is None:
            await self.connect()
        assert self._redis is not None  # noqa: S101

        try:
            await self._redis.xadd(
                DEAD_LETTER_STREAM_KEY,
                {
                    "original_entry_id": entry_id,
                    "original_fields": json.dumps(fields, ensure_ascii=False),
                    "reason": reason[:1000],
                    "dead_lettered_at": datetime.now(UTC).isoformat(),
                },
                maxlen=DEAD_LETTER_MAXLEN,
                approximate=True,
            )
            logger.warning(
                "event_queue.dead_lettered",
                entry_id=entry_id,
                stream=DEAD_LETTER_STREAM_KEY,
            )
        except Exception as e:  # noqa: BLE001 — 退避失敗でも ACK して先に進む
            logger.error(
                "event_queue.dead_letter_failed",
                entry_id=entry_id,
                error=str(e),
            )
        await self.ack(entry_id)

    async def ack(self, entry_id: str) -> None:
        """メッセージを ACK する（処理完了マーク）.

        Args:
            entry_id: ACK する Redis Stream エントリ ID
        """
        if self._redis is None:
            await self.connect()
        assert self._redis is not None  # noqa: S101

        await self._redis.xack(self._stream_key, self._consumer_group, entry_id)
        logger.debug("event_queue.acked", entry_id=entry_id)
