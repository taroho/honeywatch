"""FastAPI 依存性注入モジュール.

DB セッション取得と Basic Auth 認証のための Depends を提供する。
"""

import secrets
from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy.ext.asyncio import AsyncSession

from honeywatch.analysis.geoip import GeoIPResolver
from honeywatch.core.config import get_settings
from honeywatch.core.logging import get_logger
from honeywatch.db.session import get_session

logger = get_logger(__name__)

# Basic Auth スキーマ
security = HTTPBasic()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """DB セッションを取得する依存性.

    Yields:
        AsyncSession: SQLAlchemy 非同期セッション
    """
    async for session in get_session():
        yield session


def verify_credentials(
    request: Request,
    credentials: Annotated[HTTPBasicCredentials, Depends(security)],
) -> str:
    """Basic Auth 認証を検証する.

    認証失敗時は送信元 IP・リクエストパス・試行されたユーザー名をログに記録する
    （パスワードは記録しない）。

    Args:
        request: FastAPI リクエスト（送信元 IP とパスの記録に使用）
        credentials: 受信した Basic Auth 認証情報

    Returns:
        認証済みのユーザー名

    Raises:
        HTTPException: 認証失敗時（401）
    """
    settings = get_settings()

    # タイミング攻撃を防ぐため secrets.compare_digest を使用
    is_user_correct = secrets.compare_digest(
        credentials.username.encode("utf-8"),
        settings.api.auth_user.encode("utf-8"),
    )
    is_password_correct = secrets.compare_digest(
        credentials.password.encode("utf-8"),
        settings.api.auth_password.encode("utf-8"),
    )

    if not (is_user_correct and is_password_correct):
        logger.warning(
            "api.auth_failed",
            client_ip=request.client.host if request.client else None,
            path=request.url.path,
            username=credentials.username[:100],
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )

    return credentials.username


def get_geoip_resolver(request: Request) -> GeoIPResolver:
    """アプリ起動時に構築された GeoIP_Resolver を返す依存性.

    ``lifespan`` で ``app.state.geoip_resolver`` に格納したシングルトンインスタンスを
    取得する。リクエストごとに ``.mmdb`` を再ロードしないための仕組み。

    Args:
        request: FastAPI リクエスト（app.state へのアクセスに使用）

    Returns:
        GeoIPResolver: アプリ全体で共有される Resolver インスタンス
    """
    resolver: GeoIPResolver = request.app.state.geoip_resolver
    return resolver


# 型エイリアス（ルートで使用）
DbSession = Annotated[AsyncSession, Depends(get_db)]
AuthUser = Annotated[str, Depends(verify_credentials)]
GeoIPResolverDep = Annotated[GeoIPResolver, Depends(get_geoip_resolver)]
