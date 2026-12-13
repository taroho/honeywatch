"""HTTP Honeypot の待ち受けポートと記録ポートの対応表のテスト（修正 spec 2.03）."""

from honeywatch.core.config import HoneypotSettings


def test_single_listener_by_default() -> None:
    settings = HoneypotSettings(http_port=8080, http_public_port=None, http_alt_port=None)
    assert settings.http_listeners == {8080: 8080}


def test_public_port_is_recorded() -> None:
    settings = HoneypotSettings(http_port=8080, http_public_port=8080, http_alt_port=None)
    assert settings.http_listeners == {8080: 8080}


def test_alt_listener_records_its_public_port() -> None:
    """ホストの 80 → コンテナ 8081 の構成では、8081 で受けたものを 80 として記録する."""
    settings = HoneypotSettings(
        http_port=8080, http_public_port=8080, http_alt_port=8081, http_alt_public_port=80
    )
    assert settings.http_listeners == {8080: 8080, 8081: 80}


def test_alt_listener_without_public_port_records_itself() -> None:
    settings = HoneypotSettings(http_port=8080, http_alt_port=8081, http_alt_public_port=None)
    assert settings.http_listeners == {8080: 8080, 8081: 8081}


def test_alt_port_same_as_main_is_ignored() -> None:
    """主ポートと同じ値を指定しても、二重に待ち受けない."""
    settings = HoneypotSettings(http_port=8080, http_alt_port=8080, http_alt_public_port=80)
    assert settings.http_listeners == {8080: 8080}
