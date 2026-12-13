"""CredentialSettings / get_max_credential_length のテスト.

HTTP ログインフォームで収集する email / password の最大文字数
（Max_Credential_Length）のクランプ挙動を検証する。

- Property テスト（Hypothesis）: 任意整数のクランプ（design.md Property 10）
- example テスト: 環境変数未設定時のデフォルト、非整数文字列による
  フォールバック（get_settings の ValidationError 捕捉）

Redis / DB に依存しない純粋ロジック・設定レイヤーのテスト。
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from honeywatch.core import config
from honeywatch.core.config import (
    CredentialSettings,
    get_max_credential_length,
)

# =====================================================================
# プロパティテスト（Hypothesis）
# =====================================================================


# Feature: 7-feat-http-login-form-collection,
# Property 10: Max_Credential_Length は有効範囲にクランプされる
# 任意の整数 n について、n が 1〜4096 の範囲内であれば n を、
# 範囲外であれば既定値 256 を返す。
@given(n=st.integers())
@settings(max_examples=100)
def test_property_max_credential_length_clamped(n: int) -> None:
    """任意整数 n について n∈[1,4096] なら n、さもなくば 256 を返す.

    max_credential_length_raw に任意の整数を設定し、property
    max_credential_length が有効範囲へクランプされることを検証する。

    **Validates: Requirements 5.2, 5.3, 5.4**
    """
    settings_obj = CredentialSettings(max_credential_length_raw=n)
    result = settings_obj.max_credential_length

    expected = n if 1 <= n <= 4096 else 256
    assert result == expected
    # 返り値は常に有効範囲内に収まる
    assert 1 <= result <= 4096


# =====================================================================
# example テスト
# =====================================================================


def test_get_max_credential_length_default_without_env() -> None:
    """環境変数未設定時は既定値 256 を返す.

    CredentialSettings のデフォルト（max_credential_length_raw=256）が
    そのまま有効値として返ることを確認する（要件 5.2）。

    _Requirements: 5.2_
    """
    assert get_max_credential_length() == 256


def test_env_var_name_follows_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    """spec の環境変数名 CREDENTIAL_MAX_CREDENTIAL_LENGTH で設定できる.

    _Requirements: 5.3_
    """
    monkeypatch.setenv("CREDENTIAL_MAX_CREDENTIAL_LENGTH", "10")
    assert CredentialSettings().max_credential_length == 10


def test_legacy_raw_env_var_name_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """後方互換: CREDENTIAL_MAX_CREDENTIAL_LENGTH_RAW でも設定できる."""
    monkeypatch.setenv("CREDENTIAL_MAX_CREDENTIAL_LENGTH_RAW", "20")
    assert CredentialSettings().max_credential_length == 20


@pytest.mark.parametrize("value", ["abc", "1.5", ""])
def test_non_integer_env_falls_back_to_default(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """非整数の環境変数でも例外を送出せず 256 にフォールバックする.

    以前は CredentialSettings 構築時（= import 時）に ValidationError で
    プロセスが起動できなかった。

    _Requirements: 5.4_
    """
    monkeypatch.setenv("CREDENTIAL_MAX_CREDENTIAL_LENGTH", value)
    assert CredentialSettings().max_credential_length == 256


def test_get_max_credential_length_falls_back_on_settings_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """get_settings() 自体が失敗しても 256 を返す（防御的フォールバック）.

    _Requirements: 5.4_
    """

    def _raise() -> config.Settings:
        raise ValueError("settings broken")

    monkeypatch.setattr(config, "get_settings", _raise)
    assert get_max_credential_length() == 256
