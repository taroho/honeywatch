"""Redis 接続設定（パスワード）のテスト（セキュリティ精査 H2）."""

import pytest

from honeywatch.core.config import RedisSettings


def test_url_without_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REDIS_PASSWORD", raising=False)
    settings = RedisSettings(host="redis", port=6379, db=0)
    assert settings.url == "redis://redis:6379/0"


def test_url_with_password_is_percent_encoded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_PASSWORD", "p@ss/w:rd")
    settings = RedisSettings(host="redis", port=6379, db=0)
    assert settings.url == "redis://:p%40ss%2Fw%3Ard@redis:6379/0"
