"""攻撃イベント API エンドポイント.

イベント一覧のページネーション・フィルタ付き取得を提供する。
認証必須。
"""

from datetime import datetime

from fastapi import APIRouter, Query

from honeywatch.api.deps import AuthUser, DbSession
from honeywatch.collector.events import EventType
from honeywatch.db.repositories.attack import AttackEventRepository

router = APIRouter(prefix="/events", tags=["events"])

# リクエストデータ検索の最大文字数（spec 8）
MAX_SEARCH_LENGTH = 200


@router.get("")
async def list_events(
    _user: AuthUser,
    db: DbSession,
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    protocol: str | None = Query(default=None, pattern="^(ssh|http)$"),
    source_ip: str | None = Query(default=None),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    event_type: EventType | None = Query(default=None),
    q: str | None = Query(default=None, max_length=MAX_SEARCH_LENGTH),
) -> dict[str, object]:
    """攻撃イベント一覧を返す（ページネーション・フィルタ対応）.

    Args:
        page: ページ番号（1始まり）
        per_page: 1ページあたりの件数（最大100）
        protocol: プロトコルフィルタ（ssh, http）
        source_ip: 送信元 IP フィルタ
        since: 開始日時フィルタ
        until: 終了日時フィルタ
        event_type: イベントタイプフィルタ。EventType 以外の値は 422（spec 8）
        q: リクエストデータ（raw_data）の部分一致検索。前後の空白を除き、空なら
            絞り込まない（spec 8）

    Returns:
        イベント一覧とページネーション情報
    """
    repo = AttackEventRepository(db)
    events, total = await repo.list_events(
        protocol=protocol,
        source_ip=source_ip,
        since=since,
        until=until,
        event_type=event_type.value if event_type is not None else None,
        q=(q.strip() or None) if q is not None else None,
        page=page,
        per_page=per_page,
    )

    # モデルを辞書に変換
    events_data = [
        {
            "id": str(event.id),
            "timestamp": event.timestamp.isoformat(),
            "source_ip": event.source_ip,
            "source_port": event.source_port,
            "destination_port": event.destination_port,
            "protocol": event.protocol,
            "event_type": event.event_type,
            "raw_data": event.raw_data,
        }
        for event in events
    ]

    total_pages = (total + per_page - 1) // per_page

    return {
        "events": events_data,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
        },
    }
