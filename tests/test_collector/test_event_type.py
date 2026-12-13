"""イベントタイプの定義（EventType）のテスト（spec 8）.

イベントタイプの一覧はバックエンドでは EventType だけで定義している。フロントは日本語ラベルが
必要なため選択肢を別に持つので、両者が食い違っていないかをここで確かめる。
"""

import re
from pathlib import Path

from honeywatch.collector.events import AttackEvent, EventType

FRONTEND_SRC = Path(__file__).resolve().parents[2] / "frontend" / "src"


def test_event_type_values() -> None:
    assert [e.value for e in EventType] == [
        "ssh_connection",
        "ssh_login_attempt",
        "http_request",
        "http_login_attempt",
    ]


def test_event_type_is_stored_as_plain_string() -> None:
    """AttackEvent に渡しても、記録される値はただの文字列（既存データと同じ形）."""
    event = AttackEvent(
        source_ip="203.0.113.1",
        source_port=1,
        destination_port=22,
        protocol="ssh",
        event_type=EventType.SSH_LOGIN_ATTEMPT,
        raw_data={},
    )
    assert type(event.event_type) is str
    assert '"event_type":"ssh_login_attempt"' in event.model_dump_json()


def test_frontend_event_type_options_match_backend() -> None:
    """フロントの選択肢（EVENT_TYPE_OPTIONS）が EventType と同じ値の集合である."""
    source = (FRONTEND_SRC / "components" / "EventFilters.tsx").read_text(encoding="utf-8")
    block = source.split("EVENT_TYPE_OPTIONS", 1)[1].split("];", 1)[0]
    frontend = re.findall(r'value:\s*"([a-z_]+)"', block)
    assert sorted(frontend) == sorted(e.value for e in EventType)


def test_frontend_event_type_union_matches_backend() -> None:
    """フロントの型（types/index.ts の EventType）が EventType と同じ値の集合である."""
    source = (FRONTEND_SRC / "types" / "index.ts").read_text(encoding="utf-8")
    block = source.split("export type EventType", 1)[1].split(";", 1)[0]
    frontend = re.findall(r'"([a-z_]+)"', block)
    assert sorted(frontend) == sorted(e.value for e in EventType)
