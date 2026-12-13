"""API ドキュメント（/docs・/openapi.json）の公開範囲のテスト（セキュリティ精査 L1）."""

import importlib
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from honeywatch.api import main as main_module


@pytest.fixture
def reload_main(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield
    # 他のテストに影響しないよう、既定の環境でモジュールを読み込み直す
    monkeypatch.undo()
    importlib.reload(main_module)


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_docs_are_disabled_in_production(
    monkeypatch: pytest.MonkeyPatch, reload_main: None, path: str
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    module = importlib.reload(main_module)

    assert TestClient(module.app).get(path).status_code == 404


def test_docs_are_enabled_in_development(
    monkeypatch: pytest.MonkeyPatch, reload_main: None
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "development")
    module = importlib.reload(main_module)

    assert TestClient(module.app).get("/openapi.json").status_code == 200
