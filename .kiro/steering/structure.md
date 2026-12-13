# Project Structure

## ディレクトリ構成

```
honeywatch/
├── .kiro/                      # Kiro 設定
│   ├── steering/               # ステアリングルール
│   └── specs/                  # フィーチャー仕様
├── src/
│   └── honeywatch/             # Python メインパッケージ
│       ├── __main__.py         # python -m honeywatch（Worker 起動）
│       ├── worker.py           # Worker エントリーポイント
│       ├── honeypot/           # Honeypot 実装
│       │   ├── __main__.py     # 全 Honeypot の一括起動・自動再起動
│       │   ├── base.py         # Honeypot 基底クラス（Redis 断時のメモリバッファ）
│       │   ├── ssh.py          # SSH Honeypot
│       │   └── http.py         # HTTP Honeypot（/login 専用ハンドラ含む）
│       ├── collector/          # イベント収集・正規化
│       │   ├── events.py       # イベントモデル定義
│       │   └── handler.py      # EventQueue（Redis Stream、Dead Letter）
│       ├── detection/          # 攻撃分類・パターン検出
│       │   ├── classifier.py   # 攻撃タイプ・Severity 分類
│       │   ├── patterns.py     # 検知ルール（YAML）の読み込み
│       │   ├── ipcontext.py    # IP ごとの試行回数・接続ポート（Redis）
│       │   └── backfill.py     # 未分類イベントの再分類バッチ
│       ├── analysis/           # 分析ロジック
│       │   ├── ip.py           # IP 分析・リスクスコア
│       │   └── geoip.py        # GeoIP ルックアップ
│       ├── api/                # FastAPI REST API
│       │   ├── main.py         # FastAPI アプリケーション
│       │   ├── deps.py         # 依存性注入（DB セッション・Basic 認証・GeoIP）
│       │   ├── period.py       # 期間（period）変換の共通ヘルパー
│       │   └── routes/         # エンドポイント定義
│       │       ├── health.py
│       │       ├── dashboard.py
│       │       ├── attacks.py  # /events
│       │       ├── analysis.py # 攻撃タイプ・Severity・Risk ランキング・IP プロファイル
│       │       └── geo.py
│       ├── db/                 # データベース層
│       │   ├── models.py       # SQLAlchemy モデル
│       │   ├── session.py      # DB セッション管理
│       │   └── repositories/
│       │       └── attack.py   # AttackEventRepository（全クエリ）
│       ├── core/               # 共通設定・ユーティリティ
│       │   ├── config.py       # 環境設定
│       │   └── logging.py      # ロギング設定
│       └── tasks/
│           └── workers.py      # Event Worker（Redis Stream → PostgreSQL）
├── config/
│   └── detection_rules.yaml    # 検知ルール（閾値・パターン・Severity）
├── frontend/                   # React Dashboard
│   ├── package.json
│   ├── src/
│   │   ├── App.tsx             # ビュー切替（ルーティングライブラリなし）
│   │   ├── components/         # UI コンポーネント
│   │   ├── pages/              # Dashboard / EventList / IpDetail / Login
│   │   ├── hooks/              # カスタム React Hooks
│   │   ├── api/                # API クライアント
│   │   ├── utils/              # 表示用ヘルパー
│   │   ├── types/              # TypeScript 型定義
│   │   └── test/               # Vitest のセットアップ
│   └── public/
├── migrations/                 # Alembic マイグレーション
├── tests/                      # テスト（pytest）
│   ├── conftest.py
│   ├── test_honeypot/
│   ├── test_collector/
│   ├── test_detection/
│   ├── test_analysis/
│   ├── test_api/
│   ├── test_core/
│   ├── test_tasks/
│   ├── integration/            # testcontainers の結合テスト
│   └── e2e/                    # Docker Compose の E2E テスト
├── docker/                     # Docker 関連
│   ├── Dockerfile
│   ├── Dockerfile.frontend
│   ├── nginx-frontend.conf
│   └── docker-compose.yml
├── docs/                       # プロジェクトドキュメント
├── pyproject.toml              # Python プロジェクト設定
├── alembic.ini                 # Alembic 設定
├── .env.example                # 環境変数テンプレート
└── README.md
```

予定（未実装）のモジュール: `detection/mitre.py`（MITRE ATT&CK マッピング）、`alert/`（アラート通知、spec 6 の CloudWatch 連携を含む）、`ai/`（AI 分析、Phase 4）、`analysis/timeline.py`、`api/routes/ips.py`・`alerts.py`、`db/repositories/ip.py`。非同期処理は Celery ではなく Redis Stream + asyncio の Worker で行っている。

## アーキテクチャ方針

### レイヤー構成

```
Honeypot → Collector → Detection → Database
                                       ↓
                            API → Dashboard
                                       ↓
                                  AI Analyst
```

- **Honeypot 層**: 攻撃トラフィックの受信・観測
- **Collector 層**: イベントの正規化・キューイング
- **Detection 層**: 攻撃分類・パターンマッチング
- **Database 層**: 永続化・クエリ
- **API 層**: Dashboard やクライアントへのデータ提供
- **AI 層**: 高レベルの分析・要約

### 設計原則

- 各層は疎結合に保ち、インターフェースを通じて連携する
- Honeypot と API は別プロセスとして起動できる設計にする
- ビジネスロジックはサービス層（detection, analysis）に集約し、API ルートは薄く保つ
- データベースアクセスはリポジトリパターンで抽象化する
- 設定は環境変数 + `core/config.py` で一元管理する

### 命名規則

- Python モジュール・変数: `snake_case`
- Python クラス: `PascalCase`
- React コンポーネント: `PascalCase`
- TypeScript 変数・関数: `camelCase`
- API エンドポイント: `kebab-case`（例: `/api/v1/attack-logs`）
- DB テーブル: `snake_case`（複数形、例: `attack_events`）
