# HoneyWatch

**Honeypot-Based Attack Monitoring & Analysis Platform**

インターネット上の不審なアクセスを Honeypot で観測し、攻撃パターンを分析・可視化するセキュリティ監視プラットフォーム。

## アーキテクチャ

```
                Internet
                   │
         ┌─────────▼─────────┐
         │     Honeypots     │
         │  SSH(:22)         │
         │  HTTP(:80/:8080)  │
         └─────────┬─────────┘
                   │
          ┌────────▼────────┐
          │  Redis Stream   │
          └────────┬────────┘
                   │
          ┌────────▼────────┐
          │  Event Worker   │
          └────────┬────────┘
                   │
          ┌────────▼────────┐
          │   PostgreSQL    │
          └────────┬────────┘
                   │
          ┌────────▼────────┐
          │  FastAPI (:8000)│
          └────────┬────────┘
                   │
          ┌────────▼────────┐
          │ Dashboard(:3000)│
          └─────────────────┘
```

## クイックスタート

### 前提条件

- Docker / Docker Compose
- Python 3.12+ / uv（ローカル開発時）
- Node.js 20+（フロントエンド開発時）

### 全サービス一括起動（Docker Compose）

```bash
# 環境変数ファイルを準備
cp .env.example .env

# compose の変数展開（${DB_PASSWORD} 等）がルートの .env を読めるように、
# docker/ 内に .env のシンボリックリンクを作る（初回のみ）
ln -sf ../.env docker/.env

# 全サービスをビルド・起動（docker/ の compose ファイルを指定して実行）
docker compose -f docker/docker-compose.yml up --build -d

# マイグレーション実行
docker compose -f docker/docker-compose.yml exec api alembic upgrade head

# ログ確認
docker compose -f docker/docker-compose.yml logs -f
```

起動後:
- Dashboard: http://localhost:3000
- API: http://localhost:8000/api/v1/health
- SSH Honeypot: localhost:22（ホスト 22 → コンテナ 2222）
- HTTP Honeypot: http://localhost:80（コンテナ 8081）/ http://localhost:8080（コンテナ 8080）。宛先ポートは 80 / 8080 として区別して記録する

※ ホストの 22 / 80 番を使うため、ホストで sshd や Web サーバーが動いていると起動できない。

### ローカル開発（個別起動）

```bash
# Python 依存インストール
uv sync --extra dev

# PostgreSQL / Redis を起動（Docker）
docker compose -f docker/docker-compose.yml up -d postgres redis

# マイグレーション実行（リポジトリ直下で実行する。alembic.ini は直下にある）
uv run alembic upgrade head

# API サーバー起動
uv run uvicorn honeywatch.api.main:app --reload

# Honeypot 起動（別ターミナル）
uv run python -m honeywatch.honeypot

# Worker 起動（別ターミナル）
uv run python -m honeywatch.worker

# フロントエンド起動（別ターミナル）
cd frontend
npm install
npm run dev
```

※ `uv run` で個別起動したとき、`.env` から読まれるのは `ENVIRONMENT` と `LOG_LEVEL` だけで、
`DB_*` / `REDIS_*` / `API_*` などのプレフィックス付きの値はコードの既定値になる
（OS の環境変数として渡した場合は反映される）。Docker Compose では `env_file` で渡すので反映される。
個別起動の Honeypot は SSH 2222 / HTTP 8080 で待ち受ける。

## テスト接続

### SSH Honeypot テスト

```bash
# SSH 接続を試行（常に認証失敗する）
# Docker Compose で起動した場合はホストの 22 番、個別起動の場合は 2222 番
ssh -p 22 test@localhost
ssh -p 2222 test@localhost
```

### HTTP Honeypot テスト

```bash
# 各種パスへリクエスト
curl http://localhost:8080/
curl http://localhost:8080/admin
curl http://localhost:8080/api/users
curl http://localhost:8080/wp-login.php
```

### API テスト

```bash
# ヘルスチェック（認証不要）
curl http://localhost:8000/api/v1/health

# サマリー（Basic Auth 必須）
curl -u admin:changeme http://localhost:8000/api/v1/dashboard/summary

# イベント一覧
curl -u admin:changeme http://localhost:8000/api/v1/events
# イベントタイプの絞り込みとリクエストデータの検索（大文字・小文字を区別しない部分一致）
curl -u admin:changeme "http://localhost:8000/api/v1/events?event_type=http_request&q=wget"

# タイムライン
curl -u admin:changeme "http://localhost:8000/api/v1/dashboard/timeline?period=24h&interval=1h"
```

## コマンド一覧

| 操作 | コマンド |
|------|---------|
| 依存インストール | `uv sync --extra dev` |
| API 起動 | `uv run uvicorn honeywatch.api.main:app --reload` |
| Honeypot 起動 | `uv run python -m honeywatch.honeypot` |
| Worker 起動 | `uv run python -m honeywatch.worker` |
| マイグレーション実行 | `uv run alembic upgrade head` |
| マイグレーション作成 | `uv run alembic revision --autogenerate -m "description"` |
| テスト | `uv run pytest`（Docker があれば testcontainers の結合テストも実行。E2E は除外） |
| E2E テスト | `uv run pytest -m e2e`（Docker Compose で全サービスを起動して確認。数分かかる） |
| フロントエンドテスト | `cd frontend && npm test` |
| リント | `uv run ruff check .` |
| フォーマット | `uv run ruff format .` |
| 型チェック | `uv run mypy src/` |
| フロントエンド開発 | `cd frontend && npm run dev` |
| フロントエンドビルド | `cd frontend && npm run build` |

## 環境変数

`.env.example` を参照。主な設定:

| 変数 | 説明 | デフォルト |
|------|------|-----------|
| `ENVIRONMENT` | 環境名 | development |
| `LOG_LEVEL` | ログレベル | INFO |
| `DB_HOST` | PostgreSQL ホスト | localhost |
| `DB_PASSWORD` | DB パスワード | honeywatch |
| `REDIS_HOST` | Redis ホスト | localhost |
| `REDIS_PASSWORD` | Redis のパスワード（requirepass）。空なら認証なし。本番では必ず設定する | 空 |
| `HONEYPOT_SSH_PORT` | SSH Honeypot のコンテナ内リッスンポート | 2222 |
| `HONEYPOT_SSH_PUBLIC_PORT` | SSH イベントの `destination_port` に記録する公開ポート | `HONEYPOT_SSH_PORT` と同じ（本番は 22） |
| `HONEYPOT_SSH_SERVER_VERSION` | クライアントに返す SSH バナー | OpenSSH を模した文字列 |
| `HONEYPOT_HTTP_PORT` | HTTP Honeypot のコンテナ内リッスンポート | 8080 |
| `HONEYPOT_HTTP_PUBLIC_PORT` | HTTP イベントの `destination_port` に記録する公開ポート | `HONEYPOT_HTTP_PORT` と同じ |
| `API_AUTH_USER` | API 認証ユーザー | admin |
| `API_AUTH_PASSWORD` | API 認証パスワード | changeme |
| `GEOIP_ENABLED` / `GEOIP_DATABASE_PATH` / `GEOIP_CACHE_SIZE` | GeoIP の有効化・.mmdb のパス・キャッシュ件数 | true / `data/geoip/GeoLite2-City.mmdb` / 10000 |
| `CREDENTIAL_MAX_CREDENTIAL_LENGTH` | ログインフォームで保存する email / password の最大文字数（1〜4096） | 256 |
| `WORKER_NAME` | Worker の consumer 名 | worker-1 |

## セキュリティ注意事項

- **本番デプロイ時は必ず `API_AUTH_PASSWORD` を変更してください**
- Honeypot は意図的に外部公開しますが、管理ポート（API / Dashboard）は `127.0.0.1` にしかバインドしていません。管理 SSH（2200）のトンネル経由でアクセスしてください
- 攻撃者が試したパスワードは、分析のため**平文で**保存します（理由とリスクは `docs/architecture.md` を参照）
- 本番では `REDIS_PASSWORD` も設定してください。Honeypot のコンテナは Redis にしか届かないネットワークに分けてあり、DB や API のパスワードは渡していません（`docs/security.md` を参照）
- Security Group で Honeypot ポート（22 / 80 / 8080）のみ全開放、管理 SSH（2200）は自分の IP のみ許可

## プロジェクト構成

```
honeywatch/
├── src/honeywatch/       # Python バックエンド
│   ├── analysis/         # IP 分析・Risk Score・GeoIP
│   ├── api/              # FastAPI REST API
│   ├── collector/        # イベント収集・Redis Stream
│   ├── core/             # 設定・ログ
│   ├── db/               # SQLAlchemy / Repository
│   ├── detection/        # 攻撃分類・検知ルール・再分類（backfill）
│   ├── honeypot/         # SSH / HTTP Honeypot
│   └── tasks/            # Event Worker
├── config/               # 検知ルール（detection_rules.yaml）
├── frontend/             # React Dashboard
├── docker/               # Docker Compose / Dockerfile
├── migrations/           # Alembic マイグレーション
└── tests/                # pytest テスト
```