"""HTTP Honeypot 実装.

aiohttp を使用して HTTP サーバーを模倣する。
一般的な Web サーバー（Apache）を装い、すべてのリクエストを記録する。
"""

import asyncio
import json
from dataclasses import dataclass
from urllib.parse import parse_qs

from aiohttp import web

from honeywatch.collector.events import AttackEvent, EventType, HTTPEventData
from honeywatch.collector.handler import EventQueue
from honeywatch.core.config import get_max_credential_length, get_settings
from honeywatch.core.logging import get_logger
from honeywatch.honeypot.base import BaseHoneypot

logger = get_logger(__name__)

# レスポンスヘッダー: 一般的な Apache サーバーを偽装
FAKE_SERVER_HEADERS = {
    "Server": "Apache/2.4.41 (Ubuntu)",
    "X-Powered-By": "PHP/7.4.3",
}

# パス別レスポンス HTML テンプレート
HTML_INDEX = """<!DOCTYPE html>
<html>
<head><title>Welcome</title></head>
<body>
<h1>It works!</h1>
<p>This is the default web page for this server.</p>
</body>
</html>"""

HTML_LOGIN = """<!DOCTYPE html>
<html>
<head><title>Login</title></head>
<body>
<h1>Authorization Required</h1>
<form method="POST" action="/login">
    <label>Username: <input type="text" name="user"></label><br>
    <label>Password: <input type="password" name="pass"></label><br>
    <input type="submit" value="Login">
</form>
</body>
</html>"""

# email / password のみを持つ簡易ログインフォーム（要件 1.1〜1.3）。
# /login 専用ハンドラ（_handle_login）が GET で 200、POST で 401 とともに返す。
# 入力名は email / password の 2 つのみ、単一の form を POST /login へ送信する。
HTML_LOGIN_EMAIL = """<!DOCTYPE html>
<html>
<head><title>Login</title></head>
<body>
<h1>Authorization Required</h1>
<form method="POST" action="/login">
    <label>Email: <input type="email" name="email"></label><br>
    <label>Password: <input type="password" name="password"></label><br>
    <input type="submit" value="Login">
</form>
</body>
</html>"""

HTML_404 = """<!DOCTYPE html>
<html>
<head><title>404 Not Found</title></head>
<body>
<h1>Not Found</h1>
<p>The requested URL was not found on this server.</p>
<hr>
<address>Apache/2.4.41 (Ubuntu) Server</address>
</body>
</html>"""

ROBOTS_TXT = """User-agent: *
Disallow: /admin/
Disallow: /api/
Disallow: /private/
"""

# 管理系パス（401 を返す対象）。
# `/login` は email/password 専用フォームを扱う `_handle_login` に委譲するため、
# ここには含めない（他の管理系パスの 401 挙動は従来どおり維持する）。
ADMIN_PATHS = {"/admin", "/wp-admin", "/administrator", "/wp-login.php"}

# ログインエンドポイントのパス（正規化後に比較する基準値）
LOGIN_PATH = "/login"

# リクエストボディの上限サイズ（1 MB）。これを超える GET/POST は 413 で拒否し、
# 超過分のボディを永続化しない（要件 1.6）。
MAX_BODY_SIZE = 1_048_576

# 本文を同時に読み込むリクエスト数の上限（セキュリティ精査 M1）。
# 1 件あたり最大 MAX_BODY_SIZE を読み込むため、同時実行数を抑えて
# 大量アクセス時のメモリ使用量を「上限 × 1 MB」程度に収める。
# 上限に達しているときは本文を読まずに（body_preview なしで）記録を続ける。
MAX_CONCURRENT_BODY_READS = 32
# 本文の読み込みにかけてよい最大秒数。少しずつ送ってくる遅いクライアントが
# 読み込み枠を占有し続けるのを防ぐ。超えた場合は本文なしとして扱う。
BODY_READ_TIMEOUT = 10.0

# ログインエンドポイントで許可する HTTP メソッド（要件 1.7）。
# これ以外のメソッドは 405 を返す。
LOGIN_ALLOWED_METHODS = {"GET", "POST"}

# body_preview に保持する生ボディの先頭バイト数。
# 攻撃者が送信した生ペイロードの観測用。1 KB を超える RCE ペイロード
# （Base64 エンコードされた複数コマンドや末尾のダウンロード元 URL 等。
# 例: CVE-2024-4577 系の PHP-CGI argument injection）を末尾まで取り切るため
# 8 KB とする（修正 spec 7.02。従来は 1024）。読み取り上限 MAX_BODY_SIZE（1 MB）
# とは別レイヤーで、あくまで「保存する断片の長さ」を表す。
BODY_PREVIEW_LIMIT = 8192


def _raw_query(request: web.Request) -> str | None:
    """クエリ文字列を、送られてきたまま（URL エンコード済み）の形で返す（修正 spec 7.03）.

    ``request.path`` には ``?`` より後ろが含まれないため、クエリに入れた攻撃
    （``/shell?cmd=;wget ...`` や CVE-2024-4577 の ``?%ADd+allow_url_include=1`` など）が
    記録から抜け落ちていた。デコードすると ``%AD`` のようなバイト列の痕跡が消えるため、
    記録には送られてきたままの形を使い、分類側でデコードして検査する。

    Args:
        request: 受信した HTTP リクエスト

    Returns:
        クエリ文字列。無い場合は None。
    """
    # request.rel_url.raw_query_string は yarl が正規化する（%3d → %3D、%2F → / など）ため、
    # リクエスト行の生の値（raw_path）から `?` より後ろを取り出す。
    _path, sep, query = request.raw_path.partition("?")
    return query if sep and query else None


def _body_preview_from_bytes(body: bytes) -> str | None:
    """生ボディの先頭 BODY_PREVIEW_LIMIT バイトを文字列化する（修正 spec 7.01）.

    全リクエスト経路（``_handle_request`` / ``_handle_login``）の ``body_preview``
    表現を一貫させる。非空なら先頭 BODY_PREVIEW_LIMIT バイトを UTF-8（デコード
    不能バイトは置換）で文字列化し、空ボディは None を返す。``errors="replace"``
    のため UnicodeDecodeError を送出しない。

    Args:
        body: リクエストボディのバイト列。

    Returns:
        先頭 BODY_PREVIEW_LIMIT バイトの文字列。空ボディ時は None。
    """
    if not body:
        return None
    return body[:BODY_PREVIEW_LIMIT].decode("utf-8", errors="replace")


@dataclass
class CredentialSubmission:
    """ログインフォームから抽出した認証情報（Honeypot 内部の中間表現）.

    email / password は常に str であり、フィールドが欠落・空・form 解析失敗の
    いずれの場合も空文字列（長さ 0）となる（要件 2.2, 2.3, 2.5）。各値は
    Max_Credential_Length 以下に切り詰め済み（要件 2.4）。parsed は form 形式
    として解析に成功したか（要件 2.5 の判定用）を表す。

    Attributes:
        email: 抽出した email（切り詰め後、平文）。欠落・空・解析失敗時は空文字列。
        password: 抽出した password（切り詰め後、平文の原文）。欠落・空・解析失敗時は空文字列。
        parsed: form 形式としてボディを解析できたか。
    """

    email: str
    password: str
    parsed: bool


def _truncate(value: str, limit: int) -> str:
    """文字列を先頭 limit 文字に切り詰める（コードポイント単位）.

    要件は「文字数」基準のため、バイト単位ではなく Python の str スライス
    （コードポイント単位）で切り詰める（要件 2.4, 5.5）。

    Args:
        value: 切り詰め対象の文字列。
        limit: 保持する先頭の文字数（Max_Credential_Length）。

    Returns:
        先頭 limit 文字へ切り詰めた文字列（長さは limit 以下）。
    """
    return value[:limit]


class HTTPHoneypot(BaseHoneypot):
    """HTTP Honeypot.

    aiohttp を使って HTTP サーバーを模倣する。
    一般的な Web サーバーのレスポンスを返しつつ、全リクエストを記録する。
    """

    def __init__(self, event_queue: EventQueue) -> None:
        """HTTP Honeypot を初期化する.

        Args:
            event_queue: イベント投入先の EventQueue インスタンス
        """
        super().__init__(event_queue)
        settings = get_settings()
        self._host = settings.honeypot.http_host
        # コンテナ内でリッスンするポート
        self._port = settings.honeypot.http_port
        # イベントに記録する宛先ポート（外部公開ポート）
        self._reported_port = settings.honeypot.http_reported_port
        # 待ち受けポート（コンテナ内）→ 記録する宛先ポート。2 つ目の待ち受けポート
        # （HONEYPOT_HTTP_ALT_PORT）があれば含まれる（修正 spec 2.03）
        self._listeners = settings.honeypot.http_listeners
        self._app: web.Application | None = None
        self._runner: web.AppRunner | None = None
        self._sites: list[web.TCPSite] = []
        # 本文の同時読み込み数を制限するセマフォ（MAX_CONCURRENT_BODY_READS）
        self._body_read_slots = asyncio.Semaphore(MAX_CONCURRENT_BODY_READS)

    @property
    def name(self) -> str:
        """Honeypot 名を返す."""
        return "http"

    @property
    def port(self) -> int:
        """リッスンポートを返す."""
        return self._port

    async def start(self) -> None:
        """HTTP Honeypot サーバーを起動し、停止されるまで待機する."""
        # バッファ flush ループを開始
        await self.start_flush_loop()

        # aiohttp アプリケーション作成
        self._app = web.Application()
        self._app.router.add_route("*", "/{path:.*}", self._handle_request)

        # サーバー起動
        self._runner = web.AppRunner(self._app)
        await self._runner.setup()
        for listen_port in self._listeners:
            site = web.TCPSite(self._runner, self._host, listen_port)
            await site.start()
            self._sites.append(site)

        logger.info(
            "http_honeypot.started",
            host=self._host,
            ports=self._listeners,
        )

        # 停止されるまで無限待機（stop() で CancelledError が発生する）
        try:
            await asyncio.get_event_loop().create_future()
        except asyncio.CancelledError:
            pass

    async def stop(self) -> None:
        """HTTP Honeypot サーバーを停止する."""
        await self.stop_flush_loop()

        for site in self._sites:
            await site.stop()
        self._sites = []
        if self._runner is not None:
            await self._runner.cleanup()

        logger.info("http_honeypot.stopped")

    def _destination_port(self, request: web.Request) -> int:
        """リクエストを受けた待ち受けポートから、記録する宛先ポートを返す（修正 spec 2.03）.

        Args:
            request: 受信した HTTP リクエスト

        Returns:
            記録する宛先ポート。待ち受けポートが分からない場合は主ポートの公開ポート。
        """
        sockname = request.transport.get_extra_info("sockname") if request.transport else None
        if isinstance(sockname, tuple) and len(sockname) >= 2:
            return self._listeners.get(sockname[1], self._reported_port)
        return self._reported_port

    async def _handle_request(self, request: web.Request) -> web.Response:
        """全リクエストを処理し、イベントを記録してレスポンスを返す.

        Args:
            request: 受信した HTTP リクエスト

        Returns:
            パスに応じた HTTP レスポンス
        """
        # /login は専用ハンドラへ委譲する（要件 1）。
        # path を正規化（末尾スラッシュ除去・小文字化）して判定する。
        # _determine_response 内の ADMIN_PATHS 判定（path.rstrip("/").lower()）と
        # 同じ正規化規則に揃え、/login/ や /LOGIN も同一エンドポイントとして扱う。
        normalized_path = request.path.rstrip("/").lower()
        if normalized_path == LOGIN_PATH:
            return await self._handle_login(request)

        # /login 以外は従来どおりの全リクエスト記録パスを実行する（挙動不変）。
        # リクエスト情報を収集
        source_ip = request.remote or "0.0.0.0"
        # aiohttp では remote にポート情報が含まれない場合がある
        peername = request.transport.get_extra_info("peername") if request.transport else None
        source_port = peername[1] if peername else 0

        # リクエストボディの先頭 BODY_PREVIEW_LIMIT バイトを取得（共通ヘルパで文字列化）
        # 上限（MAX_BODY_SIZE）超過・読み取り失敗・読み込み枠の不足のときは None。
        body_bytes = await self._read_body_limited(request)
        body_preview = _body_preview_from_bytes(body_bytes) if body_bytes is not None else None

        # ヘッダーを辞書に変換
        headers = {k: v for k, v in request.headers.items()}
        user_agent = request.headers.get("User-Agent", "")

        # レスポンスを決定
        response_status, response_body, content_type = self._determine_response(
            request.method, request.path
        )

        # イベントデータ生成
        http_data = HTTPEventData(
            method=request.method,
            path=request.path,
            query=_raw_query(request),
            headers=headers,
            user_agent=user_agent,
            body_preview=body_preview,
            status_code=response_status,
        )

        event = AttackEvent(
            source_ip=source_ip,
            source_port=source_port,
            destination_port=self._destination_port(request),
            protocol="http",
            event_type=EventType.HTTP_REQUEST,
            raw_data=http_data.model_dump(),
        )

        # イベントをキューに投入
        await self.emit_event(event)

        logger.info(
            "http_honeypot.request",
            source_ip=source_ip,
            method=request.method,
            path=request.path,
            user_agent=user_agent[:100],
            status=response_status,
        )

        # レスポンスを返す
        return web.Response(
            status=response_status,
            text=response_body,
            content_type=content_type,
            headers=FAKE_SERVER_HEADERS,
        )

    async def _read_body_limited(self, request: web.Request) -> bytes | None:
        """ボディを MAX_BODY_SIZE まで読み取る（要件 1.6）.

        次の 2 系統で上限を打ち切る。

        1. ``Content-Length`` ヘッダーが MAX_BODY_SIZE を超えると宣言している
           場合、ボディを読まずに即座に ``None`` を返す（宣言された超過分を
           永続化しない）。
        2. 逐次読み取り（``request.content``）の累積サイズが MAX_BODY_SIZE を
           超えた時点で読み取りを打ち切り ``None`` を返す（Content-Length が
           無い / 過少申告のケースに備える）。

        読み取り中に例外が発生した場合は、既存 ``_handle_request`` の方針
        （ボディ取得失敗は記録して継続）を踏襲し、デバッグログを出して空ボディ
        （``b""``）として継続する（要件 2.5 の「記録処理を中断しない」に整合）。

        大量アクセス対策（セキュリティ精査 M1）として、同時に本文を読み込む
        リクエスト数を MAX_CONCURRENT_BODY_READS に制限し、1 件の読み込みは
        BODY_READ_TIMEOUT 秒で打ち切る。枠が空いていない場合とタイムアウトした
        場合は、本文を読まずに空ボディ（``b""``）として記録を続ける。

        Args:
            request: 受信した HTTP リクエスト。

        Returns:
            読み取ったボディのバイト列。上限超過時は ``None``、読み取り例外時は
            空ボディ ``b""``。
        """
        # 1) Content-Length による事前判定（宣言値が上限超なら読まずに拒否）。
        content_length = request.content_length
        if content_length is not None and content_length > MAX_BODY_SIZE:
            return None

        # 読み込み枠が埋まっている場合は待たずに本文なしで続ける（M1）。
        if self._body_read_slots.locked():
            logger.debug("http_honeypot.body_read_skipped", reason="too_many_concurrent_reads")
            return b""

        # 2) 逐次読み取り。累積サイズが上限を超えた時点で打ち切る。
        chunks: list[bytes] = []
        total = 0
        async with self._body_read_slots:
            try:
                async with asyncio.timeout(BODY_READ_TIMEOUT):
                    async for chunk in request.content.iter_chunked(8192):
                        total += len(chunk)
                        if total > MAX_BODY_SIZE:
                            # 超過分は保持せず拒否する（要件 1.6）。
                            return None
                        chunks.append(chunk)
            except TimeoutError:
                logger.debug("http_honeypot.body_read_timeout", timeout=BODY_READ_TIMEOUT)
                return b""
            except Exception as e:  # noqa: BLE001 — ボディ取得失敗は記録して継続
                logger.debug("http_honeypot.body_read_failed", error=str(e))
                return b""

        return b"".join(chunks)

    async def _handle_login(self, request: web.Request) -> web.Response:
        """``/login`` の GET / POST を処理する（要件 1）.

        - GET: ``HTML_LOGIN_EMAIL`` を 200 + 偽装ヘッダーで返す（要件 1.1〜1.4）。
        - POST: ボディ上限を確認し、超過時は 413（イベント発行しない、要件 1.6）。
          上限内なら認証情報を抽出し、``http_login_attempt`` イベントを 1 件発行
          して 401 を返す（要件 1.5。イベント発行の詳細は後続タスクで拡張）。
        - GET / POST 以外のメソッド: http_request イベントを記録して 405（要件 1.7）。

        いずれのレスポンスにも ``FAKE_SERVER_HEADERS`` を付与する（要件 1.4）。
        ログには path / status / method / email 長・エラー種別のみを記録し、
        password 平文および email 値そのものは出力しない（要件 5.6）。

        Args:
            request: 受信した HTTP リクエスト（path は /login に正規化済み）。

        Returns:
            メソッド・ボディサイズに応じた HTTP レスポンス。
        """
        method = request.method

        # GET / POST 以外は許可しない（要件 1.7）。
        # /login 以外のパスと同じく「全リクエストを記録する」方針に合わせ、
        # http_request イベントとして記録してから 405 を返す（spec 7 design.md:368）。
        if method not in LOGIN_ALLOWED_METHODS:
            raw_body = await self._read_body_limited(request)
            peername = request.transport.get_extra_info("peername") if request.transport else None
            not_allowed_data = HTTPEventData(
                method=method,
                path=request.path,
                query=_raw_query(request),
                headers={k: v for k, v in request.headers.items()},
                user_agent=request.headers.get("User-Agent", ""),
                # 1 MB 超（None）のボディは保存しない
                body_preview=_body_preview_from_bytes(raw_body) if raw_body else None,
                status_code=405,
            )
            await self.emit_event(
                AttackEvent(
                    source_ip=request.remote or "0.0.0.0",
                    source_port=peername[1] if peername else 0,
                    destination_port=self._destination_port(request),
                    protocol="http",
                    event_type=EventType.HTTP_REQUEST,
                    raw_data=not_allowed_data.model_dump(),
                )
            )
            logger.info(
                "http_honeypot.login_method_not_allowed",
                method=method,
                path=LOGIN_PATH,
                status=405,
            )
            return web.Response(
                status=405,
                text="Method Not Allowed",
                content_type="text/plain",
                headers=FAKE_SERVER_HEADERS,
            )

        # GET: ログインフォームを 200 で返す（要件 1.1〜1.4）。
        if method == "GET":
            # ログインページへのアクセス自体も観測価値があるため、他パスと同様に
            # http_request イベントとして記録する（email/password は未送信なので None）。
            source_ip = request.remote or "0.0.0.0"
            peername = request.transport.get_extra_info("peername") if request.transport else None
            source_port = peername[1] if peername else 0
            get_event_data = HTTPEventData(
                method=method,
                path=request.path,
                query=_raw_query(request),
                headers={k: v for k, v in request.headers.items()},
                user_agent=request.headers.get("User-Agent", ""),
                body_preview=None,
                status_code=200,
            )
            get_event = AttackEvent(
                source_ip=source_ip,
                source_port=source_port,
                destination_port=self._destination_port(request),
                protocol="http",
                event_type=EventType.HTTP_REQUEST,
                raw_data=get_event_data.model_dump(),
            )
            await self.emit_event(get_event)
            logger.info(
                "http_honeypot.login_form",
                method=method,
                path=LOGIN_PATH,
                status=200,
            )
            return web.Response(
                status=200,
                text=HTML_LOGIN_EMAIL,
                content_type="text/html",
                headers=FAKE_SERVER_HEADERS,
            )

        # POST: ボディ上限を確認する（要件 1.6）。
        raw_body = await self._read_body_limited(request)
        if raw_body is None:
            # 上限超過。イベントは発行せず 413 を返す（超過分を永続化しない）。
            logger.info(
                "http_honeypot.login_payload_too_large",
                method=method,
                path=LOGIN_PATH,
                status=413,
            )
            return web.Response(
                status=413,
                text="Payload Too Large",
                content_type="text/plain",
                headers=FAKE_SERVER_HEADERS,
            )

        # 認証情報を抽出する（切り詰め・form 解析失敗ハンドリングは _extract_credentials
        # 内で完結し、例外は送出しない）。POST の正常系イベント発行（HTTPEventData の
        # email/password 設定・AttackEvent 生成・emit_event）はこの経路で行う。
        submission = self._extract_credentials(raw_body, request.headers.get("Content-Type"))

        # 「実際に存在し非空だったか」を空文字判定で確認し、存在かつ非空のときのみ
        # raw_data に str を設定、それ以外は None とする（要件 2.2/2.3 と 3.4 の整合）。
        email_value = submission.email if submission.email else None
        password_value = submission.password if submission.password else None

        # 読み取り済みボディ（raw_body）を再利用して生ボディ先頭断片を保持する
        # （修正 spec 7.01 要件 1.1, 1.4）。raw_body はこの時点で必ず bytes
        # （上限超過の None は手前の 413 経路で早期 return 済み）。空ボディは None
        # （要件 1.3）。構造化フィールド（email/password）と併せて両方保持する。
        body_preview = _body_preview_from_bytes(raw_body)

        source_ip = request.remote or "0.0.0.0"
        peername = request.transport.get_extra_info("peername") if request.transport else None
        source_port = peername[1] if peername else 0

        http_data = HTTPEventData(
            method=method,
            path=request.path,
            query=_raw_query(request),
            headers={k: v for k, v in request.headers.items()},
            user_agent=request.headers.get("User-Agent", ""),
            body_preview=body_preview,
            status_code=401,
            email=email_value,
            password=password_value,
        )

        event = AttackEvent(
            source_ip=source_ip,
            source_port=source_port,
            destination_port=self._destination_port(request),
            protocol="http",
            event_type=EventType.HTTP_LOGIN_ATTEMPT,
            raw_data=http_data.model_dump(),
        )

        # 発行はここで 1 回だけ行う（二重発行を避けるため _handle_request の
        # 記録パスは通さない）。
        await self.emit_event(event)

        # ログは password 平文・email 値そのものを出さず、email 長のみを記録する。
        logger.info(
            "http_honeypot.login_attempt",
            method=method,
            path=LOGIN_PATH,
            status=401,
            email_length=len(submission.email),
            parsed=submission.parsed,
        )

        # 認証失敗を模す 401 を返す（要件 1.5）。
        return web.Response(
            status=401,
            text=HTML_LOGIN_EMAIL,
            content_type="text/html",
            headers=FAKE_SERVER_HEADERS,
        )

    def _determine_response(self, method: str, path: str) -> tuple[int, str, str]:
        """パスに応じたレスポンスを決定する.

        Args:
            method: HTTP メソッド
            path: リクエストパス

        Returns:
            (ステータスコード, レスポンスボディ, Content-Type) のタプル
        """
        # ルートパス
        if path == "/" or path == "":
            return 200, HTML_INDEX, "text/html"

        # robots.txt
        if path == "/robots.txt":
            return 200, ROBOTS_TXT, "text/plain"

        # 管理系パス（ログインフォームを返す）
        path_lower = path.rstrip("/").lower()
        if path_lower in ADMIN_PATHS:
            return 401, HTML_LOGIN, "text/html"

        # API パス（JSON エラーを返す）。/api そのものと /api/ 配下だけを対象にし、
        # /api.php や /apiary のような別パスは 404 にする。
        if path == "/api" or path.startswith("/api/"):
            return 403, '{"error": "Forbidden", "message": "Access denied"}', "application/json"

        # その他（404）
        return 404, HTML_404, "text/html"

    def _extract_credentials(
        self, raw_body: bytes, content_type: str | None = None
    ) -> CredentialSubmission:
        """ログインボディから email / password を抽出・切り詰めする（要件 2）.

        Content-Type に応じて解析方法を切り替える。

        - ``application/x-www-form-urlencoded``、または Content-Type が無い場合:
          ``urllib.parse.parse_qs`` で form として解析する。Content-Type を付けずに
          form を送るボットが多いため、無い場合も form として扱う。
        - ``application/json``（``+json`` を含む）: JSON オブジェクトとして解析し、
          ``email`` / ``password`` キーの文字列値を取り出す。JSON で認証情報を送る
          ログイン試行も構造化して記録するため（form だけだと取りこぼしていた）。
        - それ以外（multipart、text/plain 等）: 解析しない。

        抽出した値は Max_Credential_Length で切り詰める（要件 2.1, 2.4）。フィールドが
        存在しない、または値が空のときは空文字列とする（要件 2.2, 2.3）。解析しない
        形式・解析に失敗したボディ（不正な UTF-8 / JSON、JSON がオブジェクトでない）・
        空ボディは、email / password を空文字列、``parsed=False`` とし、例外を送出しない
        （要件 2.5）。

        切り詰め後の email / password の「実際に存在し非空だったか」は、
        空文字列か否かで判定できる（後段のイベント生成で raw_data の null 変換に
        用いる）。

        Args:
            raw_body: リクエストボディのバイト列。
            content_type: リクエストの Content-Type ヘッダー値（パラメータ付き可）。
                None または空文字列は「指定なし」として form 扱いにする。

        Returns:
            抽出・切り詰め済みの CredentialSubmission。
        """
        limit = get_max_credential_length()
        not_parsed = CredentialSubmission(email="", password="", parsed=False)

        if not raw_body:
            return not_parsed

        mime = (content_type or "").split(";", 1)[0].strip().lower()
        is_json = mime == "application/json" or mime.endswith("+json")
        is_form = mime in ("", "application/x-www-form-urlencoded")
        if not (is_json or is_form):
            return not_parsed

        # ボディを UTF-8 としてデコードする。デコードできない（ランダムバイト等）
        # 場合は解析不能とみなす（要件 2.5）。
        try:
            decoded = raw_body.decode("utf-8")
        except UnicodeDecodeError:
            return not_parsed

        email = ""
        password = ""
        if is_json:
            try:
                payload = json.loads(decoded)
            except ValueError:
                return not_parsed
            if not isinstance(payload, dict):
                return not_parsed
            email_value = payload.get("email")
            password_value = payload.get("password")
            email = email_value if isinstance(email_value, str) else ""
            password = password_value if isinstance(password_value, str) else ""
        else:
            # parse_qs は値をリストで返すため先頭要素を採用する。欠落時は空文字列。
            parsed_qs = parse_qs(decoded, keep_blank_values=True)
            email_values = parsed_qs.get("email", [])
            password_values = parsed_qs.get("password", [])
            email = email_values[0] if email_values else ""
            password = password_values[0] if password_values else ""

        return CredentialSubmission(
            email=_truncate(email, limit),
            password=_truncate(password, limit),
            parsed=True,
        )
