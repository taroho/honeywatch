"""Docker Compose で全サービスを起動する E2E テスト.

spec 1 design.md の Testing Strategy:「Docker Compose 起動 → テスト接続 → DB 確認」。

既定の `uv run pytest` では実行しない（イメージのビルドに数分かかるため）。
`uv run pytest -m e2e` で実行する。Docker / docker compose が無ければ skip する。

本番の compose ファイルに tests/e2e/docker-compose.e2e.yml を重ね、
別プロジェクト名・高番ポートで起動するので、動作中のスタックとは衝突しない。
終了時に `down -v` でコンテナとボリュームを削除する。
"""

import base64
import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import asyncssh
import pytest

pytestmark = pytest.mark.e2e

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = [
    "docker",
    "compose",
    "--env-file",
    str(REPO_ROOT / "tests/e2e/e2e.env"),
    "-f",
    str(REPO_ROOT / "docker/docker-compose.yml"),
    "-f",
    str(REPO_ROOT / "tests/e2e/docker-compose.e2e.yml"),
]
API = "http://127.0.0.1:18000/api/v1"
HTTP_HONEYPOT = "http://127.0.0.1:18080"
DASHBOARD = "http://127.0.0.1:13000"
AUTH = "Basic " + base64.b64encode(b"e2e-admin:e2e-secret").decode()


def _compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — 固定の docker compose コマンド
        [*COMPOSE, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=check
    )


def _get(
    url: str,
    *,
    auth: bool = False,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, str]:
    req = urllib.request.Request(url, method=method, data=data, headers=headers or {})  # noqa: S310
    if auth:
        req.add_header("Authorization", AUTH)
    try:
        with urllib.request.urlopen(req, timeout=10) as res:  # noqa: S310 — ローカルのテスト用 URL
            return res.status, res.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def _wait_until(fn: Any, timeout: float = 120.0, interval: float = 2.0) -> Any:
    deadline = time.monotonic() + timeout
    last: Any = None
    while time.monotonic() < deadline:
        try:
            last = fn()
            if last:
                return last
        except Exception as e:  # noqa: BLE001 — 起動待ちの間の接続エラーは想定内
            last = e
        time.sleep(interval)
    raise AssertionError(f"タイムアウト: 最後の結果 = {last!r}")


@pytest.fixture(scope="module")
def stack() -> Iterator[None]:
    if shutil.which("docker") is None or _compose("version", check=False).returncode != 0:
        pytest.skip("docker compose が使えないため E2E テストを skip")
    _compose("down", "-v", check=False)
    up = _compose("up", "--build", "-d", "--wait", "--wait-timeout", "300", check=False)
    if up.returncode != 0:
        logs = _compose("logs", "--tail", "50", check=False).stdout
        _compose("down", "-v", check=False)
        pytest.fail(f"compose up に失敗しました\n{up.stderr}\n{logs}")
    try:
        _compose("exec", "-T", "api", "alembic", "upgrade", "head")
        _wait_until(lambda: _get(f"{API}/health")[0] == 200)
        yield
    finally:
        _compose("down", "-v", check=False)


def _events(protocol: str) -> list[dict[str, Any]]:
    status, body = _get(f"{API}/events?protocol={protocol}&per_page=100", auth=True)
    assert status == 200, body
    events: list[dict[str, Any]] = json.loads(body)["events"]
    return events


def _psql(sql: str) -> str:
    return _compose(
        "exec", "-T", "postgres", "psql", "-U", "honeywatch", "-d", "honeywatch", "-tAc", sql
    ).stdout.strip()


async def _ssh_login_attempt() -> None:
    with pytest.raises(asyncssh.PermissionDenied):
        async with asyncssh.connect(
            "127.0.0.1",
            port=12222,
            username="e2e-user",
            password="e2e-pass-123",
            known_hosts=None,
            client_keys=None,
            preferred_auth="password",
        ):
            pass


async def test_ssh_attempt_is_recorded(stack: None) -> None:
    await _ssh_login_attempt()

    events = _wait_until(
        lambda: [e for e in _events("ssh") if e["event_type"] == "ssh_login_attempt"]
    )
    assert events[0]["raw_data"]["username"] == "e2e-user"
    assert events[0]["raw_data"]["password"] == "e2e-pass-123"
    assert events[0]["destination_port"] == 22  # HONEYPOT_SSH_PUBLIC_PORT
    assert int(_psql("SELECT count(*) FROM attack_events WHERE protocol = 'ssh'")) >= 1


def test_http_requests_are_recorded(stack: None) -> None:
    status, _ = _get(f"{HTTP_HONEYPOT}/wp-login.php")
    assert status == 401
    status, _ = _get(
        f"{HTTP_HONEYPOT}/login",
        method="POST",
        data=b"email=e2e%40example.com&password=hunter2",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert status == 401

    def _recorded() -> bool:
        types = {(e["event_type"], e["raw_data"].get("path")) for e in _events("http")}
        return {("http_request", "/wp-login.php"), ("http_login_attempt", "/login")} <= types

    _wait_until(_recorded)
    login = [e for e in _events("http") if e["event_type"] == "http_login_attempt"][0]
    assert login["raw_data"]["email"] == "e2e@example.com"
    classified = _psql(
        "SELECT count(*) FROM attack_events WHERE protocol = 'http' AND attack_type IS NOT NULL"
    )
    assert int(classified) >= 2


def test_api_requires_auth(stack: None) -> None:
    assert _get(f"{API}/dashboard/summary")[0] == 401
    assert _get(f"{API}/dashboard/summary", auth=True)[0] == 200
    assert _get(f"{API}/health")[0] == 200


def test_dashboard_is_served(stack: None) -> None:
    status, body = _get(DASHBOARD)
    assert status == 200
    assert '<div id="root">' in body


def test_dashboard_proxies_api(stack: None) -> None:
    """Dashboard（nginx）経由で API に届く（修正 spec 1.01）."""
    status, body = _get(f"{DASHBOARD}/api/v1/health")
    assert status == 200
    assert '"healthy"' in body
