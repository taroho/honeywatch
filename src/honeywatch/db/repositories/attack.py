"""攻撃イベントリポジトリ.

AttackEventModel に対する CRUD 操作を提供する。
API 層やワーカーから利用される。
"""

from datetime import UTC, datetime, timedelta
from typing import TypedDict
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Text, cast, func, literal, literal_column, select
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession

from honeywatch.db.models import AttackEventModel

# get_timeline の集計粒度を月単位（date_trunc('month')）に切り替える番兵値（分）。
# interval_minutes がこの値以上のとき暦月バケットで集計する。30 日相当（30*24*60）。
# 通常の interval（5m/15m/1h → 5/15/60）では到達せず、1y/all のルートのみが渡す。
_MONTH_SENTINEL = 43200

# 月単位バケットの区切りに使うタイムゾーン（修正 spec 5.03 / T3）。
# Dashboard の利用者は日本時間で見るため、月の境界を日本時間の 1 日 00:00 にする
# （UTC で区切ると、毎月 1 日 00:00〜08:59 JST の攻撃が前月に数えられてしまう）。
TIMELINE_MONTH_TZ = "Asia/Tokyo"

# タイムラインの区間を 0 件で埋めるときの区間数の上限（修正 spec 5.03 / T2）。
# 通常の組み合わせ（7d × 1h = 169、1h × 5m = 13 など）では到達しない。超える場合は
# 埋めずに、集計結果（攻撃があった区間）だけを返す。
MAX_TIMELINE_BUCKETS = 10_000


def _bucket_start(ts: datetime, interval_minutes: int) -> datetime:
    """ts を含む区間の開始時刻を返す（SQL 側のバケットと同じ規則、UTC で返す）.

    Args:
        ts: タイムゾーン付きの時刻
        interval_minutes: 集計間隔（分）。_MONTH_SENTINEL 以上なら月単位。

    Returns:
        区間の開始時刻（UTC）
    """
    if interval_minutes >= _MONTH_SENTINEL:
        local = ts.astimezone(ZoneInfo(TIMELINE_MONTH_TZ))
        start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return start.astimezone(UTC)
    utc = ts.astimezone(UTC)
    if interval_minutes < 60:
        # date_bin の起点（2000-01-01 00:00 UTC）は分の倍数に揃っているので、分で切り捨てればよい
        minute = utc.minute - utc.minute % interval_minutes
        return utc.replace(minute=minute, second=0, microsecond=0)
    return utc.replace(minute=0, second=0, microsecond=0)


def _next_bucket(start: datetime, interval_minutes: int) -> datetime:
    """区間の開始時刻 start の次の区間の開始時刻を返す（UTC）."""
    if interval_minutes >= _MONTH_SENTINEL:
        local = start.astimezone(ZoneInfo(TIMELINE_MONTH_TZ))
        if local.month == 12:
            nxt = local.replace(year=local.year + 1, month=1)
        else:
            nxt = local.replace(month=local.month + 1)
        return nxt.astimezone(UTC)
    step = interval_minutes if interval_minutes < 60 else 60
    return start + timedelta(minutes=step)


def fill_timeline_gaps(
    rows: list[dict[str, object]],
    since: datetime | None,
    until: datetime,
    interval_minutes: int,
) -> list[dict[str, object]]:
    """攻撃が無かった区間を 0 件として補い、範囲内の全区間を時刻順に返す（修正 spec 5.03 / T2）.

    範囲は since を含む区間から until を含む区間まで。since が None（all）のときは、
    集計結果の最も古い区間から始める（集計結果が空なら空リストを返す）。
    区間数が MAX_TIMELINE_BUCKETS を超える場合は埋めずに rows をそのまま返す。

    Args:
        rows: get_timeline の集計結果（timestamp / total / ssh / http）
        since: 集計開始日時。None は下限なし。
        until: 集計終了日時
        interval_minutes: 集計間隔（分）。_MONTH_SENTINEL 以上なら月単位。

    Returns:
        区間ごとの集計結果（攻撃が無い区間は total / ssh / http が 0）
    """
    by_bucket: dict[datetime, dict[str, object]] = {}
    for row in rows:
        ts = row["timestamp"]
        assert isinstance(ts, datetime)  # noqa: S101
        by_bucket[ts.astimezone(UTC)] = row

    if since is not None:
        start = _bucket_start(since, interval_minutes)
    elif by_bucket:
        start = min(by_bucket)
    else:
        return []
    end = _bucket_start(until, interval_minutes)

    filled: list[dict[str, object]] = []
    current = start
    while current <= end:
        if len(filled) >= MAX_TIMELINE_BUCKETS:
            return rows
        found = by_bucket.get(current)
        filled.append(
            {
                "timestamp": current,
                "total": found["total"] if found else 0,
                "ssh": found["ssh"] if found else 0,
                "http": found["http"] if found else 0,
            }
        )
        current = _next_bucket(current, interval_minutes)
    return filled


class IPAggregate(TypedDict):
    """IP 別集計データ（プロファイル構築・Risk ランキング用）."""

    source_ip: str
    first_seen: datetime | None
    last_seen: datetime | None
    total_events: int
    attack_types: list[str]
    severities: list[str]


# raw_data から検索対象の値（入れ子を含むすべての文字列と数値）を取り出す SQL/JSON パス（spec 8）
RAW_DATA_VALUES_PATH = 'strict $.** ? (@.type() == "string" || @.type() == "number")'

# LIKE / ILIKE のエスケープ文字。検索文字列の `%` `_` `\` を文字どおりに扱うために使う（spec 8）
LIKE_ESCAPE = "\\"


def escape_like(text: str) -> str:
    """LIKE / ILIKE のパターンで特別な意味を持つ文字（`\\` `%` `_`）をエスケープする.

    Args:
        text: 検索文字列

    Returns:
        エスケープ済みの文字列（``LIKE_ESCAPE`` をエスケープ文字として使う）
    """
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class AttackEventRepository:
    """攻撃イベントのデータベース操作を抽象化するリポジトリクラス."""

    def __init__(self, session: AsyncSession) -> None:
        """リポジトリを初期化する.

        Args:
            session: SQLAlchemy 非同期セッション
        """
        self._session = session

    async def create(self, event: AttackEventModel) -> AttackEventModel:
        """攻撃イベントを新規作成する.

        Args:
            event: 保存する攻撃イベントモデルインスタンス

        Returns:
            保存されたモデルインスタンス（ID, created_at が設定済み）
        """
        self._session.add(event)
        await self._session.commit()
        await self._session.refresh(event)
        return event

    async def create_bulk(self, events: list[AttackEventModel]) -> list[AttackEventModel]:
        """複数の攻撃イベントを一括作成する.

        Args:
            events: 保存する攻撃イベントモデルのリスト

        Returns:
            保存されたモデルインスタンスのリスト
        """
        self._session.add_all(events)
        await self._session.commit()
        return events

    async def get_by_id(self, event_id: UUID) -> AttackEventModel | None:
        """ID で攻撃イベントを取得する.

        Args:
            event_id: イベント UUID

        Returns:
            見つかったイベント。存在しない場合は None。
        """
        result = await self._session.execute(
            select(AttackEventModel).where(AttackEventModel.id == event_id)
        )
        return result.scalar_one_or_none()

    async def list_events(
        self,
        *,
        protocol: str | None = None,
        source_ip: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        event_type: str | None = None,
        q: str | None = None,
        page: int = 1,
        per_page: int = 50,
    ) -> tuple[list[AttackEventModel], int]:
        """攻撃イベント一覧を取得する（フィルタ・ページネーション対応）.

        Args:
            protocol: プロトコルフィルタ（ssh, http など）
            source_ip: 送信元 IP フィルタ
            since: 開始日時フィルタ
            until: 終了日時フィルタ
            event_type: イベントタイプフィルタ（ssh_login_attempt など。spec 8）
            q: リクエストデータ（raw_data）の検索文字列。raw_data の値（入れ子を含む文字列と数値。
                キー名は対象外）に対する、大文字・小文字を区別しない部分一致（spec 8）。
                `%` と `_` は文字どおりに扱う。
            page: ページ番号（1始まり）
            per_page: 1ページあたりの件数

        Returns:
            (イベントリスト, 総件数) のタプル
        """
        conditions: list[ColumnElement[bool]] = []
        if protocol is not None:
            conditions.append(AttackEventModel.protocol == protocol)
        if source_ip is not None:
            conditions.append(AttackEventModel.source_ip == source_ip)
        if since is not None:
            conditions.append(AttackEventModel.timestamp >= since)
        if until is not None:
            conditions.append(AttackEventModel.timestamp <= until)
        if event_type is not None:
            conditions.append(AttackEventModel.event_type == event_type)
        if q:
            # キー名（"path" や "body_preview"）に当たらないよう、raw_data の値（文字列と数値。
            # headers などの入れ子も含む）だけを取り出した配列のテキストを検索する
            # raw_data 列は JSON 型なので、JSONB に変換してから SQL/JSON パスを当てる
            values = func.jsonb_path_query_array(
                cast(AttackEventModel.raw_data, JSONB),
                cast(literal(RAW_DATA_VALUES_PATH), JSONPATH),
            )
            conditions.append(cast(values, Text).ilike(f"%{escape_like(q)}%", escape=LIKE_ESCAPE))

        query = select(AttackEventModel).where(*conditions)
        count_query = select(func.count(AttackEventModel.id)).where(*conditions)

        # 総件数取得
        total_result = await self._session.execute(count_query)
        total = total_result.scalar_one()

        # ページネーション + ソート（新しい順）
        offset = (page - 1) * per_page
        query = query.order_by(AttackEventModel.timestamp.desc()).offset(offset).limit(per_page)

        result = await self._session.execute(query)
        events = list(result.scalars().all())

        return events, total

    async def get_summary(
        self,
        since: datetime | None,
        until: datetime,
    ) -> dict[str, int]:
        """指定期間の攻撃サマリーを取得する.

        Args:
            since: 集計開始日時（下限）。None の場合は下限フィルタを付けず、
                until 以前の全 Attack_Event を集計対象とする（all 期間）。
            until: 集計終了日時（上限）。常に適用される。

        Returns:
            サマリー辞書（total, unique_ips, ssh_attempts, http_attacks）
        """
        # until は常に適用し、since は None でなければ下限フィルタを追加する。
        # 非 None の since を渡す既存呼び出しは従来どおり両端フィルタとなる（後方互換）。
        base_filter = [AttackEventModel.timestamp <= until]
        if since is not None:
            base_filter.append(AttackEventModel.timestamp >= since)

        # 合計件数
        total_result = await self._session.execute(
            select(func.count(AttackEventModel.id)).where(*base_filter)
        )
        total = total_result.scalar_one()

        # ユニーク IP 数
        unique_ips_result = await self._session.execute(
            select(func.count(func.distinct(AttackEventModel.source_ip))).where(*base_filter)
        )
        unique_ips = unique_ips_result.scalar_one()

        # SSH 試行数
        ssh_result = await self._session.execute(
            select(func.count(AttackEventModel.id)).where(
                *base_filter,
                AttackEventModel.protocol == "ssh",
            )
        )
        ssh_attempts = ssh_result.scalar_one()

        # HTTP 攻撃数
        http_result = await self._session.execute(
            select(func.count(AttackEventModel.id)).where(
                *base_filter,
                AttackEventModel.protocol == "http",
            )
        )
        http_attacks = http_result.scalar_one()

        return {
            "total": total,
            "unique_ips": unique_ips,
            "ssh_attempts": ssh_attempts,
            "http_attacks": http_attacks,
        }

    async def get_top_ips(
        self,
        since: datetime | None,
        until: datetime,
        limit: int = 10,
    ) -> list[dict[str, object]]:
        """攻撃数の多い送信元 IP ランキングを取得する.

        Args:
            since: 集計開始日時（下限）。None の場合は下限フィルタを付けず、
                until 以前の全 Attack_Event を集計対象とする（all 期間）。
            until: 集計終了日時（上限）。常に適用される。
            limit: 取得件数

        Returns:
            IP ごとの集計結果リスト
        """
        # until は常に適用し、since は None でなければ下限フィルタを追加する（後方互換）。
        filters = [AttackEventModel.timestamp <= until]
        if since is not None:
            filters.append(AttackEventModel.timestamp >= since)

        result = await self._session.execute(
            select(
                AttackEventModel.source_ip,
                func.count(AttackEventModel.id).label("event_count"),
                func.min(AttackEventModel.timestamp).label("first_seen"),
                func.max(AttackEventModel.timestamp).label("last_seen"),
            )
            .where(*filters)
            .group_by(AttackEventModel.source_ip)
            .order_by(func.count(AttackEventModel.id).desc())
            .limit(limit)
        )

        rows = result.all()
        return [
            {
                "source_ip": row.source_ip,
                "event_count": row.event_count,
                "first_seen": row.first_seen,
                "last_seen": row.last_seen,
            }
            for row in rows
        ]

    async def get_timeline(
        self,
        since: datetime | None,
        until: datetime,
        interval_minutes: int = 60,
    ) -> list[dict[str, object]]:
        """時間帯別のイベント数を取得する（タイムライン用）.

        Args:
            since: 集計開始日時（下限）。None の場合は下限フィルタを付けず、
                until 以前の全 Attack_Event を集計対象とする（all 期間）。
            until: 集計終了日時（上限）。常に適用される。
            interval_minutes: 集計間隔（分）

        Returns:
            時間帯ごとの集計結果リスト。攻撃が無かった区間も total / ssh / http を 0 として
            含める（修正 spec 5.03 / T2。fill_timeline_gaps を参照）。
        """
        # PostgreSQL の date_trunc + interval でバケット集計
        # interval_minutes に応じて適切な trunc 単位を選択する。
        # 番兵値（>= _MONTH_SENTINEL）のときは暦月単位（1y/all 用）を最上位で判定する。
        if interval_minutes >= _MONTH_SENTINEL:
            # 月の境界は日本時間（TIMELINE_MONTH_TZ）で区切る（修正 spec 5.03 / T3）。
            # date_trunc の第 3 引数（PG12+）で、指定タイムゾーンの月初を timestamptz で返す。
            trunc_expr = func.date_trunc("month", AttackEventModel.timestamp, TIMELINE_MONTH_TZ)
        elif interval_minutes < 60:
            # 1 時間未満（5m / 15m）は date_bin（PG14+）で interval_minutes 分の境界に
            # 丸める（5 分なら 00/05/10…、15 分なら 00/15/30/45）。date_trunc には
            # 5 分・15 分の単位が無い。値は int に限定しているので SQL に直接埋め込んでよい。
            minutes = int(interval_minutes)
            trunc_expr = func.date_bin(
                literal_column(f"INTERVAL '{minutes} minutes'"),
                AttackEventModel.timestamp,
                literal_column("TIMESTAMPTZ '2000-01-01 00:00:00+00'"),
            )
        else:
            trunc_expr = func.date_trunc("hour", AttackEventModel.timestamp)

        # until は常に適用し、since は None でなければ下限フィルタを追加する（後方互換）。
        filters = [AttackEventModel.timestamp <= until]
        if since is not None:
            filters.append(AttackEventModel.timestamp >= since)

        result = await self._session.execute(
            select(
                trunc_expr.label("bucket"),
                func.count(AttackEventModel.id).label("total"),
                func.count(AttackEventModel.id)
                .filter(AttackEventModel.protocol == "ssh")
                .label("ssh"),
                func.count(AttackEventModel.id)
                .filter(AttackEventModel.protocol == "http")
                .label("http"),
            )
            .where(*filters)
            .group_by("bucket")
            .order_by("bucket")
        )

        rows = result.all()
        aggregated: list[dict[str, object]] = [
            {
                "timestamp": row.bucket,
                "total": row.total,
                "ssh": row.ssh,
                "http": row.http,
            }
            for row in rows
        ]
        return fill_timeline_gaps(aggregated, since, until, interval_minutes)

    async def get_ip_counts(
        self,
        since: datetime | None,
        until: datetime | None,
    ) -> list[tuple[str, int]]:
        """期間内の source_ip 別イベント件数を返す（国別集計の入力）.

        国別集計（CountryAggregator）の入力となる「IP と件数」の一覧を取得する。
        地理変換は行わず、DB では source_ip 単位の件数集計のみを担う
        （スキーマ変更なし方針のため、地理情報は DB に保持しない）。

        期間フィルタは AttackEventModel.timestamp に対して両端を含む
        （since が None でなければ ``>= since``、until が None でなければ ``<= until``）。
        since / until がいずれも None の場合は全期間を対象とする。

        Args:
            since: 集計開始日時（両端を含む）。None の場合は下限なし。
            until: 集計終了日時（両端を含む）。None の場合は上限なし。

        Returns:
            (source_ip, count) のタプルのリスト。件数の降順で返す
            （呼び出し側でソートするため順序は問わないが、安定のため降順とする）。
        """
        query = select(
            AttackEventModel.source_ip,
            func.count(AttackEventModel.id).label("event_count"),
        )

        # 期間フィルタ（両端を含む）。両方 None の場合はフィルタなし＝全期間。
        if since is not None:
            query = query.where(AttackEventModel.timestamp >= since)
        if until is not None:
            query = query.where(AttackEventModel.timestamp <= until)

        query = query.group_by(AttackEventModel.source_ip).order_by(
            func.count(AttackEventModel.id).desc()
        )

        result = await self._session.execute(query)
        rows = result.all()
        return [(row.source_ip, row.event_count) for row in rows]

    # === Phase 2: 分析用集計メソッド ===

    async def count_by_attack_type(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[dict[str, object]]:
        """攻撃タイプ別のイベント件数を取得する.

        Args:
            since: 集計開始日時（下限）。None の場合は下限フィルタを付けず、
                until 以前の全 Attack_Event を集計対象とする（all 期間）。
            until: 集計終了日時（上限）。常に適用される。

        Returns:
            攻撃タイプごとの件数リスト
        """
        # until と attack_type の非 NULL 条件は常に適用し、
        # since は None でなければ下限フィルタを追加する（後方互換）。
        filters = [
            AttackEventModel.timestamp <= until,
            AttackEventModel.attack_type.is_not(None),
        ]
        if since is not None:
            filters.append(AttackEventModel.timestamp >= since)

        result = await self._session.execute(
            select(
                AttackEventModel.attack_type,
                func.count(AttackEventModel.id).label("cnt"),
            )
            .where(*filters)
            .group_by(AttackEventModel.attack_type)
            .order_by(func.count(AttackEventModel.id).desc())
        )
        rows = result.all()
        return [{"attack_type": row.attack_type, "count": row.cnt} for row in rows]

    async def count_by_severity(
        self,
        since: datetime | None,
        until: datetime,
    ) -> dict[str, int]:
        """Severity 別のイベント件数を取得する.

        Args:
            since: 集計開始日時（下限）。None の場合は下限フィルタを付けず、
                until 以前の全 Attack_Event を集計対象とする（all 期間）。
            until: 集計終了日時（上限）。常に適用される。

        Returns:
            Severity をキー、件数を値とする辞書
        """
        # until と severity の非 NULL 条件は常に適用し、
        # since は None でなければ下限フィルタを追加する（後方互換）。
        filters = [
            AttackEventModel.timestamp <= until,
            AttackEventModel.severity.is_not(None),
        ]
        if since is not None:
            filters.append(AttackEventModel.timestamp >= since)

        result = await self._session.execute(
            select(
                AttackEventModel.severity,
                func.count(AttackEventModel.id).label("cnt"),
            )
            .where(*filters)
            .group_by(AttackEventModel.severity)
        )
        rows = result.all()
        return {row.severity: row.cnt for row in rows}

    async def get_ip_aggregate(
        self,
        source_ip: str,
    ) -> IPAggregate | None:
        """指定 IP の集計データを取得する（プロファイル構築用）.

        Args:
            source_ip: 送信元 IP

        Returns:
            集計データ（初回・最終観測、総数、攻撃タイプ・Severity 一覧）。
            該当イベントがなければ None。
        """
        # 基本統計（初回・最終・総数）
        stats_result = await self._session.execute(
            select(
                func.min(AttackEventModel.timestamp).label("first_seen"),
                func.max(AttackEventModel.timestamp).label("last_seen"),
                func.count(AttackEventModel.id).label("total"),
            ).where(AttackEventModel.source_ip == source_ip)
        )
        stats = stats_result.one_or_none()
        if stats is None or stats.total == 0:
            return None

        # 観測された攻撃タイプ・Severity 一覧
        types_result = await self._session.execute(
            select(func.distinct(AttackEventModel.attack_type)).where(
                AttackEventModel.source_ip == source_ip,
                AttackEventModel.attack_type.is_not(None),
            )
        )
        attack_types = [row[0] for row in types_result.all()]

        sev_result = await self._session.execute(
            select(AttackEventModel.severity).where(
                AttackEventModel.source_ip == source_ip,
                AttackEventModel.severity.is_not(None),
            )
        )
        severities = [row[0] for row in sev_result.all()]

        return IPAggregate(
            source_ip=source_ip,
            first_seen=stats.first_seen,
            last_seen=stats.last_seen,
            total_events=stats.total,
            attack_types=attack_types,
            severities=severities,
        )

    async def get_ip_aggregates_for_ranking(
        self,
        since: datetime | None,
        until: datetime,
        limit: int = 100,
    ) -> list[IPAggregate]:
        """Risk ランキング算出用に、IP 別の集計データを取得する.

        イベント数の多い順に候補を絞り込み、各 IP の攻撃タイプ・Severity を返す。
        Risk Score の算出は呼び出し側（RiskScorer）で行う。

        Args:
            since: 集計開始日時（下限）。None の場合は下限フィルタを付けず、
                until 以前の全 Attack_Event を集計対象とする（all 期間）。
            until: 集計終了日時（上限）。常に適用される。
            limit: 対象とする上位 IP 数

        Returns:
            IP 別集計データのリスト
        """
        # until は常に適用し、since は None でなければ下限フィルタを追加する（後方互換）。
        # 下限フィルタは先頭の絞り込みクエリ（イベント数上位 IP の選定）にのみ適用する。
        filters = [AttackEventModel.timestamp <= until]
        if since is not None:
            filters.append(AttackEventModel.timestamp >= since)

        # まずイベント数上位の IP を絞り込む
        top_ips_result = await self._session.execute(
            select(
                AttackEventModel.source_ip,
                func.count(AttackEventModel.id).label("total"),
                func.min(AttackEventModel.timestamp).label("first_seen"),
                func.max(AttackEventModel.timestamp).label("last_seen"),
            )
            .where(*filters)
            .group_by(AttackEventModel.source_ip)
            .order_by(func.count(AttackEventModel.id).desc())
            .limit(limit)
        )
        top_ips = top_ips_result.all()

        aggregates: list[IPAggregate] = []
        for ip_row in top_ips:
            # 各 IP の攻撃タイプ・Severity を取得
            types_result = await self._session.execute(
                select(AttackEventModel.attack_type).where(
                    AttackEventModel.source_ip == ip_row.source_ip,
                    AttackEventModel.attack_type.is_not(None),
                )
            )
            attack_types = [row[0] for row in types_result.all()]

            sev_result = await self._session.execute(
                select(AttackEventModel.severity).where(
                    AttackEventModel.source_ip == ip_row.source_ip,
                    AttackEventModel.severity.is_not(None),
                )
            )
            severities = [row[0] for row in sev_result.all()]

            aggregates.append(
                IPAggregate(
                    source_ip=ip_row.source_ip,
                    first_seen=ip_row.first_seen,
                    last_seen=ip_row.last_seen,
                    total_events=ip_row.total,
                    attack_types=attack_types,
                    severities=severities,
                )
            )

        return aggregates
