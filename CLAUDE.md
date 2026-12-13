# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## プロジェクト概要

HoneyWatch は Honeypot ベースの攻撃監視・分析プラットフォーム（ポートフォリオ作品）。SSH / HTTP の Honeypot で攻撃を記録し、Worker が分類して PostgreSQL に保存し、FastAPI と React の Dashboard で可視化する。ドキュメント・docstring・コメント・ログメッセージは日本語で書かれているので、編集時も日本語を維持すること。

## コマンド

Python 3.12+、パッケージ管理は `uv`。依存インストールは `uv sync --extra dev`。非ログインシェルでは `uv` に PATH が通っていないことがあるので、その場合は `export PATH="$HOME/.local/bin:$PATH"` を実行する。

```bash
uv run pytest                                      # 全テスト（asyncio_mode=auto）。E2E は除外
uv run pytest -m "not integration"                 # Docker を使う結合テスト（tests/integration）も除外
uv run pytest -m e2e                               # Docker Compose で全サービスを起動する E2E（数分かかる）
uv run pytest tests/test_detection/test_classifier.py::test_command_injection_detected   # 単一テスト
uv run ruff check .        # リント（line-length 100、bandit の "S" ルールを含む）
uv run ruff format .
uv run mypy src/           # strict モード、pydantic プラグイン

uv run alembic upgrade head
uv run alembic revision --autogenerate -m "description"   # migrations/versions は NNN_ 連番で命名

# 各プロセス（それぞれ単独で起動。Postgres と Redis が必要）
cd docker && docker compose up -d postgres redis
uv run uvicorn honeywatch.api.main:app --reload    # API :8000
uv run python -m honeywatch.honeypot               # SSH :2222、HTTP :8080
uv run python -m honeywatch.worker                 # Redis Stream → Postgres
uv run python -m honeywatch.detection.backfill     # attack_type IS NULL の行を再分類

# フロントエンド（Vite 開発サーバー :3000 が /api を localhost:8000 にプロキシ）
cd frontend && npm install && npm run dev
cd frontend && npm run build   # tsc -b && vite build
cd frontend && npm test        # Vitest + React Testing Library（jsdom）
# npm run lint は定義されているが frontend/ に eslint.config.* が無いため動かない。型チェックは build の tsc -b に頼る

# フルスタック
cd docker && docker compose up --build -d && docker compose exec api alembic upgrade head
```

API は `/api/v1/health` 以外の全ルートで HTTP Basic 認証が必要（デフォルトは `.env` の `admin` / `changeme`）。

## アーキテクチャ

処理の流れ: Honeypot → Redis Stream → Event Worker（分類）→ PostgreSQL → FastAPI → React Dashboard。Honeypot と API は別プロセス（別コンテナ）。Honeypot は外部公開用の `honeypot_net` と、Redis だけがいる `redis_net` にしかつながらず、DB・API・Worker（`internal_net`）へは届かない。Honeypot には `env_file` を使わず必要な変数だけを compose の変数展開で渡すので、Honeypot に新しい設定を足すときは `docker-compose.yml` の honeypot の `environment` にも追加すること。外部に公開するのは Honeypot だけ（ホストの 22 → 2222、80 → 8081、8080 → 8080）で、DB・Redis・API・Dashboard は `127.0.0.1` にのみバインドする。

- **`collector/`**: 共通のイベントモデルは `AttackEvent`（Pydantic）。イベントタイプの一覧は `EventType`（StrEnum）だけで定義し、Honeypot・分類・API が参照する。タイプを足すときはフロントの `EVENT_TYPE_OPTIONS`（`EventFilters.tsx`）と型 `EventType`（`types/index.ts`）にも追加する（食い違いは `tests/test_collector/test_event_type.py` が検出する）。`EventQueue` が Redis Stream をラップする。Honeypot は XADD で投入し、Worker は Consumer Group（XREADGROUP）で消費して ACK する。
- **`honeypot/`**: `BaseHoneypot.emit_event()` が Redis に投入する。Redis 停止中は最大 10,000 件をメモリに保持し、復旧後に flush する。`honeypot/__main__.py` は全 Honeypot を起動し、クラッシュ時は自動再起動（連続 5 回まで）、SIGTERM / SIGINT でグレースフルに停止する。SSH は asyncssh で認証を常に失敗させ、HTTP は aiohttp でパス別に応答しつつログインフォームの入力を収集する。
- **`tasks/workers.py`**: `EventWorker` はイベントごとに分類を 1 回だけ行い、その後 DB への INSERT をリトライする。ACK するのは INSERT 成功後のみで、失敗したイベントは Redis に未 ACK のまま残る。分類に失敗した場合は `suspicious_request` / LOW にフォールバックし、イベントを失わない。
- **`detection/`**: `AttackClassifier` は優先度順に判定する: command_injection > credential_attack > brute_force > port_scan > http_scan > suspicious_request。Severity も付与する。閾値とパターンは `config/detection_rules.yaml`（`DetectionRuleLoader` が読み込む）にあるので、調整はコードではなくこのファイルで行う。`IPContextStore` は IP ごとの試行回数（brute_force の時間窓）と接続ポート（port_scan の時間窓）を Redis の Sorted Set に保持する。`backfill.py` は Redis を使わずメモリ上で数えるが、時間窓は使わず全期間の累積件数で近似している（Worker の分類結果と一致しないことがある）。
- **`analysis/`**: IP ごとの Risk Score（0〜100）と `GeoIPResolver`。GeoIP は MaxMind の `.mmdb` を読む（`docs/geoip-setup.md` 参照）。API の `lifespan` で 1 回だけ構築して `app.state` に保持する。フェイルセーフ設計で、DB ファイルが無くても例外を出さず「未解決」を返す。
- **`db/`**: asyncpg を使った非同期 SQLAlchemy。クエリはすべて `repositories/attack.py`（`AttackEventRepository`）を経由させ、API ルートは薄く保つ。主テーブルは `attack_events`。
- **`api/`**: ルートは `/api/v1` 配下。`deps.py` に `DbSession`・`AuthUser`・`GeoIPResolverDep` の型エイリアスがある。`period` パラメータを受けるルート（dashboard / analysis / `geo/top-ips`）は必ず `api/period.py` の `PERIOD_PATTERN` と `resolve_period_range` を使う。期間は `1h|6h|24h|7d|1y|all`。例外として `/geo/country-summary` は period ではなく ISO8601 の `start` / `end` を受け取り、フロントの `utils/period.ts` が period から変換して渡す。
- **`core/config.py`**: pydantic-settings で、環境変数のプレフィックス（`DB_`・`REDIS_`・`HONEYPOT_`・`API_`・`GEOIP_`・`CREDENTIAL_`）ごとに設定グループを分け、`.env` から読み込む。参照は `get_settings()` 経由。Honeypot はコンテナ内ポート（SSH 2222、HTTP 8080 と 2 つ目の 8081）で待ち受け、記録する `destination_port` は `HONEYPOT_*_PUBLIC_PORT`（2 つ目は `HONEYPOT_HTTP_ALT_PUBLIC_PORT`）で決まる。本番ではホストの 22 → 2222、80 → 8081、8080 → 8080 にマッピングし、80 宛てと 8080 宛てを区別して記録する。
- **`frontend/`**: React 18・TypeScript・Vite・Tailwind・Recharts。API 呼び出しごとに `src/hooks/` にフックがあり、Basic 認証付きの fetch クライアントは `src/api/client.ts`。認証情報はログイン画面で入力し、localStorage に保持する。

攻撃者が試した認証情報は分析のため意図的に**平文で**保存している（`docs/architecture.md` 参照）。README の「SHA-256 で保存」という記述は古い。

## テストの方針

- `tests/integration/` は testcontainers で実 PostgreSQL / Redis を起動し、Alembic のマイグレーションを当てて動かす。Docker が無ければ skip される。各モジュールは `get_settings` を名前で import しているため、接続先の差し替えは `container_settings` フィクスチャでモジュールごとに行う。
- `tests/e2e/` は `docker/docker-compose.yml` に `tests/e2e/docker-compose.e2e.yml` を重ねて、別プロジェクト名・高番ポート・テスト用の `tests/e2e/e2e.env` で起動する。終了時に `down -v` する。

- API テストは実 DB に接続しない。`app.dependency_overrides` で `get_db` / `verify_credentials` を差し替え、`AttackEventRepository` はルートモジュールのパス（例: `honeywatch.api.routes.dashboard.AttackEventRepository`）で patch する。`TestClient(app)` は `with` を**使わず**に生成し、lifespan（DB と GeoIP の初期化）を走らせない。
- Hypothesis によるプロパティテストを多用している。多くのテストは spec の「Property N」や要件 ID を参照している。

## spec 駆動のワークフロー

機能追加とバグ修正は `.kiro/specs/<N>-feat-*` または `<N.NN>-fix-*/`（requirements.md・design.md・tasks.md）で計画されている。機能を変更する前に該当する spec を読むこと。`.kiro/steering/` にプロダクト・構成・技術の方針がある。ただし steering のディレクトリ構成には未実装のモジュール（`mitre.py`・`alert/`・`ai/`・Celery）も含まれているので、実際に何があるかは `src/` で確認すること。

## コードスタイル

- mypy strict のため、すべての関数に型アノテーションが必要。docstring は Google スタイル。非同期処理は asyncio で統一。
- Ruff は `S104` を無視する（Honeypot は意図的に 0.0.0.0 にバインドするため）。テストでは `assert` とダミー認証情報（S101 / S105〜S107）を許可している。ソースでは型の絞り込みに `assert x is not None  # noqa: S101` を使っている。
- 命名: API パスは kebab-case、DB テーブルは複数形の snake_case。
