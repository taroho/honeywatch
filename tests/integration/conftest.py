"""実 PostgreSQL / Redis を testcontainers で起動する結合テスト用フィクスチャ.

spec 1 design.md の Testing Strategy（Event Queue / Worker の結合テスト、pytest + testcontainers）。
Docker が使えない環境ではモジュールごと skip する。

コンテナはテストセッションで 1 回だけ起動し、各テストの前に
attack_events を TRUNCATE、Redis を FLUSHALL して独立性を保つ。
"""

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

docker = pytest.importorskip("docker")
pytest.importorskip("testcontainers")

from sqlalchemy import text  # noqa: E402
from testcontainers.postgres import PostgresContainer  # noqa: E402
from testcontainers.redis import RedisContainer  # noqa: E402

from honeywatch.core import config  # noqa: E402
from honeywatch.db import session as db_session  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]


def _docker_available() -> bool:
    try:
        docker.from_env().ping()
    except Exception:  # noqa: BLE001
        return False
    return True


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)
            if not _docker_available():
                item.add_marker(pytest.mark.skip(reason="Docker が使えないため結合テストを skip"))


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer("postgres:16-alpine", driver="asyncpg") as pg:
        yield pg


@pytest.fixture(scope="session")
def redis_container() -> Iterator[RedisContainer]:
    with RedisContainer("redis:7-alpine") as rc:
        yield rc


@pytest.fixture(scope="session")
def db_url(postgres: PostgresContainer) -> str:
    """Alembic のマイグレーションを head まで適用した DB の接続 URL."""
    from alembic import command
    from alembic.config import Config

    url = postgres.get_connection_url()
    settings = config.Settings(
        db=config.DatabaseSettings(
            host=postgres.get_container_host_ip(),
            port=int(postgres.get_exposed_port(5432)),
            user=postgres.username,
            password=postgres.password,
            name=postgres.dbname,
        )
    )
    # migrations/env.py は get_settings() から URL を作るため、差し替えてから実行する
    original = config.get_settings
    config.get_settings = lambda: settings
    try:
        cfg = Config(str(REPO_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
        command.upgrade(cfg, "head")
    finally:
        config.get_settings = original
    return url


@pytest.fixture(scope="session")
def redis_url(redis_container: RedisContainer) -> str:
    host = redis_container.get_container_host_ip()
    port = redis_container.get_exposed_port(6379)
    return f"redis://{host}:{port}/0"


@pytest.fixture
async def db(db_url: str) -> AsyncIterator[None]:
    """テストごとに DB を初期化して空にする."""
    db_session.init_db(db_url)
    async for s in db_session.get_session():
        await s.execute(text("TRUNCATE attack_events"))
        await s.commit()
    yield
    await db_session.close_db()
    db_session._session_factory = None


@pytest.fixture
async def redis_clean(redis_url: str) -> AsyncIterator[str]:
    import redis.asyncio as aioredis

    client = aioredis.from_url(redis_url)
    await client.flushall()
    await client.aclose()
    yield redis_url


@pytest.fixture
def container_settings(
    monkeypatch: pytest.MonkeyPatch,
    postgres: PostgresContainer,
    redis_container: RedisContainer,
) -> config.Settings:
    """Worker などが get_settings() で読む接続先をテスト用コンテナに向ける.

    各モジュールは get_settings を名前で import しているため、モジュールごとに差し替える。
    """
    settings = config.Settings(
        db=config.DatabaseSettings(
            host=postgres.get_container_host_ip(),
            port=int(postgres.get_exposed_port(5432)),
            user=postgres.username,
            password=postgres.password,
            name=postgres.dbname,
        ),
        redis=config.RedisSettings(
            host=redis_container.get_container_host_ip(),
            port=int(redis_container.get_exposed_port(6379)),
        ),
    )
    import honeywatch.collector.handler as handler
    import honeywatch.detection.ipcontext as ipcontext
    import honeywatch.tasks.workers as workers

    for module in (config, handler, ipcontext, workers, db_session):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    return settings
