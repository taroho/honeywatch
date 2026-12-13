# Architecture

## 概要

HoneyWatch は Honeypot で攻撃を観測し、イベントとして収集・永続化し、Dashboard で可視化するプラットフォームです。

本ドキュメントでは、システムの全体構成と各設計判断の根拠を説明します。

## システム構成

```
                    Internet
                       │
             ┌─────────▼─────────┐
             │     Honeypots     │
             │  SSH (:22)        │
             │  HTTP (:80/:8080) │
             └─────────┬─────────┘
                       │ XADD
                       ▼
              ┌─────────────────┐
              │  Redis Stream   │
              └────────┬────────┘
                       │ XREADGROUP
                       ▼
              ┌─────────────────┐
              │  Event Worker   │
              └────────┬────────┘
                       │ INSERT
                       ▼
              ┌─────────────────┐
              │  PostgreSQL     │
              └────────┬────────┘
                       │ SELECT
                       ▼
              ┌─────────────────┐
              │  FastAPI API    │
              └────────┬────────┘
                       │ HTTP
                       ▼
              ┌─────────────────┐
              │  Dashboard      │
              └─────────────────┘
```

## 設計判断とその根拠

### なぜ Honeypot と API を分離したか

Honeypot は攻撃者に直接さらすコンポーネントです。万が一脆弱性を突かれても、管理系（API / Dashboard / DB）に到達させないために、プロセスレベルとネットワークレベルの両方で分離しています。

- プロセス分離: Honeypot のクラッシュが API に影響しない
- ネットワーク分離: Honeypot は外部公開用の `honeypot_net` と、Redis だけがいる `redis_net` にしかつながらず、DB / API / Worker へのネットワーク経路を持たない（下記「ネットワーク構成」参照）
- 本番では Security Group で追加の制御を行う（管理系ポートは `127.0.0.1` バインド + 管理 SSH トンネル）

### なぜ Redis Stream を中間キューにしたか

Honeypot から直接 DB に書くと:

1. DB 障害時にイベントが消失する
2. 大量アクセス時に DB がボトルネックになる
3. Honeypot プロセスが DB 接続の責任を持つことになり複雑化する

Redis Stream を挟むことで:

- **耐障害性**: DB ダウン中もイベントは Redis に未 ACK のまま蓄積され、復旧後に再処理される（Worker は未 ACK のイベントを起動時と 60 秒ごとに読み直す）。処理できないイベント（壊れたデータ、制約違反）は Dead Letter Stream `honeywatch:events:dead` に退避する
- **バッファリング**: 攻撃のバースト時も Honeypot はブロックされない
- **責務の分離**: Honeypot は「観測して投入するだけ」、Worker は「保存するだけ」

Consumer Group により将来的な Worker スケールアウトにも対応しています。

### なぜ Honeypot にメモリバッファを持たせたか

Redis すら落ちたときの最後の砦です。Honeypot 内の deque（最大10,000件）に一時保持し、Redis 復旧後に flush します。

これにより「イベントが完全に消失するシナリオ」は「Honeypot 自体のプロセスが kill される + Redis も同時に落ちている」という極端なケースに限定されます。

### なぜ asyncio ベースにしたか

Honeypot は大量の同時接続を捌く必要があります。SSH Brute Force 攻撃では1分間に数百の接続が来ることがあります。

- スレッドベース: 1接続 = 1スレッドではメモリ・スケジュール面で非効率
- asyncio: 数千の同時接続を1プロセスで軽量に処理可能
- asyncssh / aiohttp がネイティブに async 対応している

### なぜ PostgreSQL を選んだか

攻撃ログは時系列データですが、Phase 2 以降で:

- IP 別集計（GROUP BY + 集計関数）
- 複雑なフィルタ（期間 + プロトコル + IP の組み合わせ）
- 全文検索（raw_data 内の JSON パス検索）

が必要になります。これらは RDBMS が得意な領域です。TimescaleDB への拡張も容易です。

### なぜパスワードを平文で保存するか

Honeypot は攻撃者が使うパスワードを記録します。ここには2つの選択肢がありました:

- **ハッシュ保存**: DB 漏洩時の二次被害を防ぐ
- **平文保存**: 辞書攻撃の傾向分析、パスワードランキング、攻撃辞書の特定が可能

本プロジェクトでは**分析価値を優先して平文保存**を選択しました。根拠:

1. 先行事例（Cowrie 等の Honeypot 研究）は平文記録が標準
2. 「どんなパスワードが試されているか」の可視化がポートフォリオとして価値が高い
3. DB 自体が外部非公開・認証必須なのでアクセス制御で保護

リスク認識: DB が漏洩した場合、攻撃者のパスワードリストとして悪用される可能性があります。本番運用では DB のアクセス制御とバックアップの暗号化で対処します。

## ネットワーク構成

```
 honeypot_net ─────── Honeypot ← 外部公開 (0.0.0.0:22 / 80 / 8080)
                         │
 redis_net ──────────────┼──── Redis（パスワード認証、maxmemory）
                                 │
 internal_net ───────────────────┼──── PostgreSQL ── Worker ── API ── Dashboard
```

| ネットワーク | つながるコンテナ |
|------------|----------------|
| honeypot_net | Honeypot |
| redis_net | Redis, Honeypot |
| internal_net | PostgreSQL, Redis, Worker, API, Dashboard |

- Honeypot がつながるのは `honeypot_net` と `redis_net` だけ。`redis_net` には Redis しかいないので、Honeypot から DB / API / Worker へのネットワーク経路は無い
- Honeypot には `env_file` を使わず、Redis と Honeypot の設定だけを渡す（DB / API の認証情報を持たせない）
- どのネットワークにも `internal: true` は付けていない（付けると API / Dashboard / Redis をホストに公開できなくなるため）
- DB / Redis はポート公開が `127.0.0.1` のみ（外部から直接接続不可）
- API / Dashboard も `127.0.0.1` のみ（本番では管理 SSH（2200）のトンネル経由でアクセス）
- ホスト側の公開ポート: SSH 22 → コンテナ 2222、HTTP 80 → コンテナ 8081、HTTP 8080 → コンテナ 8080（受けたポートで区別し、`destination_port` は 80 / 8080 として記録する。修正 spec 2.03）

## データフロー詳細

### 1. SSH 攻撃の記録

```
攻撃者 → SSH(:22 → コンテナ :2222) → SSHHoneypotServer.validate_password()
  → パスワードを平文のまま記録
  → AttackEvent 生成
  → EventQueue.publish() → Redis Stream (XADD)
  → Event Worker (XREADGROUP)
  → AttackEventModel → PostgreSQL (INSERT)
```

### 2. HTTP 攻撃の記録

```
攻撃者 → HTTP(:80 → コンテナ :8081 / :8080 → コンテナ :8080) → HTTPHoneypot._handle_request()
  → リクエスト情報を収集（ヘッダー、ボディ先頭 8192B）
  → /login は専用ハンドラ: GET はフォームを返して記録、POST は email / password を抽出して
    http_login_attempt として記録（form / JSON に対応、1 MB 超は 413 で記録しない）、
    それ以外のメソッドは記録して 405
  → レスポンス戦略を決定（パス別）
  → AttackEvent 生成
  → EventQueue.publish() → Redis Stream
  → Worker → PostgreSQL
```

### 3. Dashboard での表示

```
ブラウザ → Nginx(:3000) → /api/* → proxy_pass → FastAPI(:8000)
  → Basic Auth 検証
  → AttackEventRepository → PostgreSQL (SELECT)
  → JSON レスポンス → React 描画
```

イベント一覧（`GET /api/v1/events`）は protocol・送信元 IP・期間・イベントタイプで絞り込め、
`q` で `raw_data` の値（path・query・本文・ヘッダー・ユーザー名など。キー名は対象外）を
大文字・小文字を区別しない部分一致で検索できる（spec 8）。検索はインデックスを使わず全行を走査する。

## 収集データ一覧

### SSH イベント

`ssh_login_attempt`（認証試行ごと）:

| フィールド | 型 | 用途 |
|-----------|-----|------|
| username | string | 辞書攻撃パターン分析 |
| password | string (平文) | パスワード傾向分析、辞書ファイル特定 |
| client_version | string | ボットネット・ツール特定 |
| connection_duration | float | 自動化 vs 手動の判別 |
| auth_success | bool | 認証成否（常に false） |

`ssh_connection`（認証試行なしで切断された接続。spec 2.01 / 2.02）:

| フィールド | 型 | 用途 |
|-----------|-----|------|
| client_version | string | ボットネット・ツール特定 |
| connection_duration | float | 自動化 vs 手動の判別 |
| auth_attempts | int | 試行回数（0） |
| connection_username | string | 接続時に提示されたユーザー名 |

### HTTP イベント

`http_request`（全リクエスト）と `http_login_attempt`（POST /login）:

| フィールド | 型 | 用途 |
|-----------|-----|------|
| method + path | string | スキャン対象の特定（path はクエリを含まない） |
| query | string | クエリ文字列（`?` より後ろ。送られてきたまま）。Command Injection 検出にも使う（spec 7.03） |
| user_agent | string | スキャナー特定 (Nmap, Nikto 等) |
| headers | dict | 攻撃ツールのフィンガープリント |
| body_preview | string (先頭 8192B) | Command Injection 検出、RCE ペイロードの再構成 |
| status_code | int | 返したレスポンスのステータス |
| email / password | string (平文) | `http_login_attempt` のみ。form または JSON から抽出（最大文字数で切り詰め） |

## Detection レイヤー（Phase 2）

Phase 2 で、Worker のイベント永続化フローに攻撃分類ステップを追加した。

### 分類フロー

```
Worker がイベント受信
  → IPContextStore（Redis）で送信元 IP の試行回数・接続ポートを更新・取得
  → AttackClassifier で attack_type を判定（優先度順）
      command_injection > credential_attack > brute_force
      > port_scan > http_scan > suspicious_request
  → SeverityEvaluator で severity を判定（HIGH / MEDIUM / LOW）
  → attack_type + severity を付与して PostgreSQL に保存
```

分類が失敗してもイベントは `suspicious_request` として保存され、消失しない。

### 判定基準の外部化

攻撃タイプの閾値・パターン、Severity 判定基準はすべて `config/detection_rules.yaml`
で管理する。閾値を変えたい場合はコードを変更せず YAML を編集して再起動するだけでよい。

### IP 分析・Risk Score

送信元 IP 単位で攻撃履歴を集約し、Risk Score（0〜100）を算出する。

```
risk_score = min(100, 頻度スコア(0-40) + 多様性スコア(0-30) + Severity スコア(最大30))
```

- 頻度スコア: 200 件で上限 40 点になる線形の式
- 多様性スコア: 攻撃タイプ 1 種類につき 10 点（上限 30）
- Severity スコア: 観測された最大 Severity（HIGH=30 / MEDIUM=15 / LOW=5）
- Risk レベル: 70 以上で HIGH、40 以上で MEDIUM、それ未満は LOW

算出結果は分析 API（`/api/v1/analysis/*`）経由で Dashboard に提供される。

### 既存データの再分類

Phase 1 で収集済みの未分類イベントは、バッチ処理（`python -m honeywatch.detection.backfill`）
で遡って分類できる。時系列順に IPContext を再構築しながら分類する。

## 今後の拡張ポイント

| Phase | 拡張内容 | アーキテクチャへの影響 |
|-------|---------|---------------------|
| Phase 2（実装済み） | 攻撃分類エンジン | Worker 内に Classification ステップを追加 |
| Phase 3 | MITRE ATT&CK mapping | 別モジュール追加（detection/mitre.py） |
| Phase 3（実装済み） | GeoIP | API がリクエストのたびに送信元 IP を解決（DB には保存しない）。国・地域・都市・緯度経度。ASN は扱わない |
| Phase 4 | AI 分析 | 別サービスとして追加。API 経由でログを渡す |
| Phase 4 | SSH 疑似シェル | 認証を限定的に成功させ、コマンド入力を記録 |
