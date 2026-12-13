"""アプリケーション設定モジュール.

環境変数から設定を読み込み、pydantic-settings で型安全に管理する。
.env ファイルからの読み込みにも対応。
"""

from typing import Any
from urllib.parse import quote

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DatabaseSettings(BaseSettings):
    """PostgreSQL データベース接続設定."""

    model_config = SettingsConfigDict(env_prefix="DB_")

    host: str = "localhost"
    port: int = 5432
    user: str = "honeywatch"
    password: str = "honeywatch"
    name: str = "honeywatch"

    @property
    def async_url(self) -> str:
        """SQLAlchemy 用の非同期接続 URL を生成する."""
        return (
            f"postgresql+asyncpg://{self.user}:{self.password}@{self.host}:{self.port}/{self.name}"
        )


class RedisSettings(BaseSettings):
    """Redis 接続設定."""

    model_config = SettingsConfigDict(env_prefix="REDIS_")

    host: str = "localhost"
    port: int = 6379
    db: int = 0
    # Redis のパスワード（requirepass）。空なら認証なしで接続する。
    # docker-compose.yml の Redis は REDIS_PASSWORD が設定されていれば requirepass を有効にする。
    password: str = ""

    @property
    def url(self) -> str:
        """Redis 接続 URL を生成する（パスワードを含むためログに出さないこと）."""
        if self.password:
            return f"redis://:{quote(self.password, safe='')}@{self.host}:{self.port}/{self.db}"
        return f"redis://{self.host}:{self.port}/{self.db}"


class HoneypotSettings(BaseSettings):
    """Honeypot サーバー設定."""

    model_config = SettingsConfigDict(env_prefix="HONEYPOT_")

    # SSH Honeypot
    ssh_host: str = "0.0.0.0"  # noqa: S104 — Honeypot は意図的に外部公開する
    # コンテナ内でリッスンするポート（非 root のため 1024 以上にする）
    ssh_port: int = 2222
    # 外部に公開されているポート（イベントの destination_port に記録する値）
    # None の場合は ssh_port を使う。ホスト 22 → コンテナ 2222 の場合は 22 を指定する。
    ssh_public_port: int | None = None
    ssh_max_auth_attempts: int = 10
    ssh_timeout: int = 30
    ssh_host_key_dir: str = "data/ssh_host_keys"
    # クライアントに広告するサーバーバナー（SSH-2.0- プレフィックスは asyncssh が自動付与する）。
    # デフォルトの "AsyncSSH_x.x.x" は Honeypot と判別されやすいため、
    # 一般的な OpenSSH のバナーを偽装して攻撃を誘引しやすくする。
    ssh_server_version: str = "OpenSSH_8.9p1 Ubuntu-3ubuntu0.10"

    # HTTP Honeypot
    http_host: str = "0.0.0.0"  # noqa: S104 — Honeypot は意図的に外部公開する
    http_port: int = 8080
    # 外部公開ポート（記録用）。None なら http_port を使う。
    http_public_port: int | None = None
    # 2 つ目の HTTP 待ち受けポート（コンテナ内）と、その外部公開ポート（記録用）。
    # http_alt_port が None なら待ち受けない。ホストの 80 番をここに転送すると、80 宛てと
    # 8080 宛てを別々のポートとして記録できる（修正 spec 2.03。以前は両方 8080 で記録していた）。
    http_alt_port: int | None = None
    http_alt_public_port: int | None = None

    @property
    def ssh_reported_port(self) -> int:
        """イベントに記録する SSH の宛先ポート（公開ポート優先）."""
        return self.ssh_public_port if self.ssh_public_port is not None else self.ssh_port

    @property
    def http_reported_port(self) -> int:
        """イベントに記録する HTTP の宛先ポート（公開ポート優先）."""
        return self.http_public_port if self.http_public_port is not None else self.http_port

    @property
    def http_listeners(self) -> dict[int, int]:
        """HTTP の待ち受けポート（コンテナ内）→ 記録する宛先ポート の対応表."""
        listeners = {self.http_port: self.http_reported_port}
        if self.http_alt_port is not None and self.http_alt_port not in listeners:
            listeners[self.http_alt_port] = (
                self.http_alt_public_port
                if self.http_alt_public_port is not None
                else self.http_alt_port
            )
        return listeners


class APISettings(BaseSettings):
    """FastAPI サーバー設定."""

    model_config = SettingsConfigDict(env_prefix="API_")

    host: str = "127.0.0.1"
    port: int = 8000
    # Basic Auth 認証情報
    auth_user: str = "admin"
    auth_password: str = "changeme"


class GeoIPSettings(BaseSettings):
    """GeoIP（GeoLite2）設定.

    MaxMind GeoLite2 データベースの参照に関する設定を環境変数
    （GEOIP_ プレフィックス）から型安全に読み込む。
    """

    model_config = SettingsConfigDict(env_prefix="GEOIP_")

    # GeoLite2-City.mmdb ファイルのパス
    database_path: str = "data/geoip/GeoLite2-City.mmdb"
    # LRU キャッシュのエントリ上限
    cache_size: int = 10000
    # 機能の有効/無効（無効時は常に未解決を返す）
    enabled: bool = True


class CredentialSettings(BaseSettings):
    """ログインフォーム認証情報の収集設定.

    HTTP ログインフォームで収集する email / password の保存時に適用する
    最大文字数（Max_Credential_Length）を環境変数（CREDENTIAL_ プレフィックス）
    から読み込む。環境変数名は ``CREDENTIAL_MAX_CREDENTIAL_LENGTH``。
    """

    model_config = SettingsConfigDict(env_prefix="CREDENTIAL_", populate_by_name=True)

    # 保存時に適用する各フィールドの最大文字数（要件 5.2〜5.4）。
    # 環境変数名は spec どおり CREDENTIAL_MAX_CREDENTIAL_LENGTH。フィールド名由来の
    # CREDENTIAL_MAX_CREDENTIAL_LENGTH_RAW も後方互換のため受け付ける。
    # 非整数は検証前に 256 へ置き換え、範囲外の値は max_credential_length property 側で
    # 256 にフォールバックする（要件 5.4）。
    max_credential_length_raw: int = Field(
        default=256,
        validation_alias=AliasChoices(
            "CREDENTIAL_MAX_CREDENTIAL_LENGTH",
            "CREDENTIAL_MAX_CREDENTIAL_LENGTH_RAW",
            "max_credential_length_raw",
        ),
    )

    @field_validator("max_credential_length_raw", mode="before")
    @classmethod
    def _fallback_non_integer(cls, value: Any) -> Any:
        """整数として解釈できない値を既定値 256 に置き換える（要件 5.4）.

        起動時に設定の検証エラーでプロセスが落ちるのを防ぐ。
        """
        try:
            return int(value)
        except (TypeError, ValueError):
            return 256

    @property
    def max_credential_length(self) -> int:
        """有効な Max_Credential_Length を返す.

        設定値が 1〜4096 の範囲内であればその値を、範囲外であれば既定値 256 を返す。

        Returns:
            有効な最大文字数。範囲外の場合は既定値 256。
        """
        value = self.max_credential_length_raw
        if 1 <= value <= 4096:
            return value
        return 256


class Settings(BaseSettings):
    """アプリケーション全体の設定を統合するルート設定クラス."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 環境名（development / production）
    environment: str = "development"
    # ログレベル
    log_level: str = "INFO"

    # サブ設定
    db: DatabaseSettings = DatabaseSettings()
    redis: RedisSettings = RedisSettings()
    honeypot: HoneypotSettings = HoneypotSettings()
    api: APISettings = APISettings()
    geoip: GeoIPSettings = GeoIPSettings()
    credential: CredentialSettings = CredentialSettings()


def get_settings() -> Settings:
    """アプリケーション設定のインスタンスを取得する."""
    return Settings()


def get_max_credential_length() -> int:
    """設定から Max_Credential_Length を取得する.

    設定の読み取りや検証に失敗した場合（例: 環境変数に非整数文字列が指定され
    pydantic の ``ValidationError`` が送出される場合など）は、例外を送出せず
    既定値 256 を返す（要件 5.4）。

    Returns:
        有効な最大文字数。読み取り/検証失敗時は既定値 256。
    """
    try:
        return get_settings().credential.max_credential_length
    except Exception:  # 設定読み取り/検証失敗時のフォールバック（要件 5.4）
        return 256
