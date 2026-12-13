"""/events エンドポイントと Basic 認証のテスト.

- spec 5 task 3.6: `/events`（Events 一覧・Recent Events）が period に依存しないこと、
  `login()` が使う `dashboard/summary`（period なし）が 200/401 を判定できること
- spec 1 design.md Error Handling: API 認証失敗を 401 で返し、ログに記録すること

テスト方針は他の API テストと同じ（get_db の差し替え + AttackEventRepository の patch、
lifespan を走らせないため TestClient を with なしで生成）。
"""

import base64
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
import structlog
from fastapi.testclient import TestClient

from honeywatch.api.deps import get_db, verify_credentials
from honeywatch.api.main import app
from honeywatch.core.config import get_settings


async def _dummy_get_db() -> Any:
    yield None


def _basic(user: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{user}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


@pytest.fixture
def client() -> Iterator[TestClient]:
    """get_db のみ差し替えたクライアント（認証は本物を使う）."""
    app.dependency_overrides[get_db] = _dummy_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def authed_client(client: TestClient) -> TestClient:
    app.dependency_overrides[verify_credentials] = lambda: "tester"
    return client


def _event() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        source_ip="203.0.113.1",
        source_port=40000,
        destination_port=22,
        protocol="ssh",
        event_type="ssh_login_attempt",
        raw_data={"username": "root"},
    )


# ------------------------------------------------------------------
# /events は period に依存しない（spec 5 task 3.6）
# ------------------------------------------------------------------
@pytest.mark.parametrize("period", [None, "1h", "1y", "all"])
def test_events_ignores_period(authed_client: TestClient, period: str | None) -> None:
    """period を付けても /events の取得条件は変わらない（since/until は None のまま）."""
    repo = AsyncMock()
    repo.list_events.return_value = ([_event()], 1)
    params = {"page": 1, "per_page": 10}
    if period is not None:
        params["period"] = period  # type: ignore[assignment]

    with patch("honeywatch.api.routes.attacks.AttackEventRepository", return_value=repo):
        res = authed_client.get("/api/v1/events", params=params)

    assert res.status_code == 200
    kwargs = repo.list_events.await_args.kwargs
    assert kwargs["since"] is None
    assert kwargs["until"] is None
    body = res.json()
    assert body["pagination"] == {"page": 1, "per_page": 10, "total": 1, "total_pages": 1}
    assert body["events"][0]["source_ip"] == "203.0.113.1"


def test_events_passes_explicit_filters(authed_client: TestClient) -> None:
    """一覧画面のフィルタ（protocol / source_ip / since / until）はそのまま渡る."""
    repo = AsyncMock()
    repo.list_events.return_value = ([], 0)
    with patch("honeywatch.api.routes.attacks.AttackEventRepository", return_value=repo):
        res = authed_client.get(
            "/api/v1/events",
            params={
                "protocol": "http",
                "source_ip": "198.51.100.7",
                "since": "2026-01-01T00:00:00Z",
                "until": "2026-01-02T00:00:00Z",
            },
        )
    assert res.status_code == 200
    kwargs = repo.list_events.await_args.kwargs
    assert kwargs["protocol"] == "http"
    assert kwargs["source_ip"] == "198.51.100.7"
    assert kwargs["since"] == datetime(2026, 1, 1, tzinfo=UTC)
    assert res.json()["pagination"]["total_pages"] == 0


# ------------------------------------------------------------------
# イベントタイプの絞り込みとリクエストデータの検索（spec 8）
# ------------------------------------------------------------------
def _list_with(authed_client: TestClient, params: dict[str, str]) -> tuple[int, dict[str, Any]]:
    repo = AsyncMock()
    repo.list_events.return_value = ([], 0)
    with patch("honeywatch.api.routes.attacks.AttackEventRepository", return_value=repo):
        res = authed_client.get("/api/v1/events", params=params)
    kwargs = repo.list_events.await_args.kwargs if repo.list_events.await_args else {}
    return res.status_code, kwargs


@pytest.mark.parametrize(
    "event_type",
    ["ssh_connection", "ssh_login_attempt", "http_request", "http_login_attempt"],
)
def test_events_passes_event_type(authed_client: TestClient, event_type: str) -> None:
    status, kwargs = _list_with(authed_client, {"event_type": event_type})
    assert status == 200
    assert kwargs["event_type"] == event_type


def test_events_rejects_unknown_event_type(authed_client: TestClient) -> None:
    status, _ = _list_with(authed_client, {"event_type": "drop_table"})
    assert status == 422


def test_events_passes_search_query_stripped(authed_client: TestClient) -> None:
    status, kwargs = _list_with(authed_client, {"q": "  wget  "})
    assert status == 200
    assert kwargs["q"] == "wget"


@pytest.mark.parametrize("q", ["", "   "])
def test_events_blank_search_is_ignored(authed_client: TestClient, q: str) -> None:
    status, kwargs = _list_with(authed_client, {"q": q})
    assert status == 200
    assert kwargs["q"] is None


def test_events_without_new_filters_passes_none(authed_client: TestClient) -> None:
    status, kwargs = _list_with(authed_client, {})
    assert status == 200
    assert kwargs["event_type"] is None
    assert kwargs["q"] is None


def test_events_rejects_too_long_search(authed_client: TestClient) -> None:
    status, _ = _list_with(authed_client, {"q": "a" * 201})
    assert status == 422


# ------------------------------------------------------------------
# Basic 認証（login() の 200/401 判定、認証失敗のログ記録）
# ------------------------------------------------------------------
_SUMMARY = {"total": 0, "unique_ips": 0, "ssh_attempts": 0, "http_attacks": 0}


def _summary_repo() -> AsyncMock:
    repo = AsyncMock()
    repo.get_summary.return_value = _SUMMARY
    return repo


def test_summary_without_period_accepts_valid_credentials(client: TestClient) -> None:
    """login() と同じく period なしの summary 呼び出しが正しい認証情報で 200 になる."""
    api = get_settings().api
    with patch(
        "honeywatch.api.routes.dashboard.AttackEventRepository", return_value=_summary_repo()
    ):
        res = client.get(
            "/api/v1/dashboard/summary", headers=_basic(api.auth_user, api.auth_password)
        )
    assert res.status_code == 200


def test_wrong_credentials_return_401_and_are_logged(client: TestClient) -> None:
    """誤った認証情報は 401 になり、送信元・パス・ユーザー名がログに残る（パスワードは残さない）."""
    with structlog.testing.capture_logs() as logs:
        res = client.get("/api/v1/dashboard/summary", headers=_basic("intruder", "S3cret-pass!"))

    assert res.status_code == 401
    assert res.headers["WWW-Authenticate"] == "Basic"
    failed = [entry for entry in logs if entry["event"] == "api.auth_failed"]
    assert len(failed) == 1
    assert failed[0]["username"] == "intruder"
    assert failed[0]["path"] == "/api/v1/dashboard/summary"
    assert "client_ip" in failed[0]
    assert not any("S3cret-pass!" in repr(entry) for entry in logs)


def test_missing_credentials_return_401(client: TestClient) -> None:
    res = client.get("/api/v1/dashboard/summary")
    assert res.status_code == 401


def test_health_does_not_require_auth(client: TestClient) -> None:
    """health は認証不要（失敗ログも出さない）."""
    with structlog.testing.capture_logs() as logs:
        res = client.get("/api/v1/health")
    assert res.status_code != 401
    assert not any(entry["event"] == "api.auth_failed" for entry in logs)
