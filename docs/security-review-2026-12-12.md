# セキュリティ精査（2026-12-12）

コードと Docker 構成をセキュリティの観点で読み、危険な箇所を洗い出した結果。
危険度は「高・中・低」の 3 段階。番号（H1 など）で参照する。

## 対応状況

L3 以外はすべて対応済み（2026-12-12）。各項目の末尾の「対応」に内容を書いた。

| 番号 | 内容 | 状況 |
|------|------|------|
| H1 | Redis の本体ストリームが際限なく大きくなる | 対応済み |
| H2 | Honeypot が乗っ取られた場合の被害範囲が広い | 対応済み |
| H3 | コンテナごとのメモリ上限が無い | 対応済み |
| M1 | 大量のアクセスでリソースを使い切られる | 対応済み（`attack_events` の保持期間は未対応） |
| M2 | Honeypot コンテナが最小限の権限で動いていない | 対応済み |
| M3 | aiohttp が古い | 対応済み（aiohttp 3.14.5、fastapi 0.168.0 / Starlette 1.10.0 に更新） |
| M4 | ビルドの再現性 | 対応済み |
| L1 | API ドキュメントが認証なしで見られる | 対応済み |
| L2 | nginx にセキュリティヘッダーが無い | 対応済み |
| L3 | Basic 認証に試行回数の制限が無い | **未対応**（対応しないと決定） |
| L4 | フロントの開発用ツールの脆弱性 | 対応済み（`npm audit` 0 件） |

本番に反映するには、`.env` に `REDIS_PASSWORD` を追加し、`docker/.env` が `../.env` へのシンボリックリンクに
なっていることを確認してから、`docker compose up --build -d` でコンテナを作り直す必要がある。

---

## 高

### H1: Redis の本体ストリームが際限なく大きくなる（攻撃が無くても起きる）
- Honeypot が Redis に投入する `xadd`（`src/honeywatch/collector/handler.py:123`）に件数の上限（`maxlen`）が無い。
- 処理済み（ACK 済み）のイベントを削除する処理（`XTRIM` / `XDEL`）もどこにも無い。そのため、これまでの全イベントが Redis のメモリに残り続ける。
- Redis 側にもメモリ上限（`maxmemory`）の設定が無い（`docker/docker-compose.yml` の redis サービス）。
- 1 件あたり最大 8KB の本文と全ヘッダーを持つため、大量のリクエストを送られると、t3.micro（メモリ 1GB）では Redis がメモリ不足で落ちるか、他のコンテナが OOM killer で止められる。
- 外部からの攻撃が無くても、通常運用だけで少しずつ増え続ける。
- 対策の例: `xadd` に `maxlen`（approximate）を付ける、または Worker が ACK 済みの古いエントリを定期的に `XTRIM` する。Redis に `maxmemory` を設定する。
- **対応:**
  - Worker が処理済み（ACK 済み）のエントリだけを削除する `EventQueue.trim_acknowledged()` を追加した。起動時と、未 ACK の定期読み直し（60 秒ごと）のたびに実行する。未配信・未 ACK のエントリは残すので、Worker が止まっていてもイベントは失われない。`xadd` に `maxlen` を付けなかったのは、未処理のイベントまで消してしまうため。
  - Redis に `--maxmemory 128mb --maxmemory-policy noeviction` を設定した。上限に達すると Redis は書き込みを拒否し（データは消さない）、Honeypot は `EventQueue.publish` が返す `ConnectionError` を受けてイベントをメモリバッファに退避する。
  - テスト: `tests/integration/test_queue_and_worker.py`（実 Redis で削除の境界を確認）、`tests/test_collector/test_handler.py`（OOM 時の扱い）

### H2: Honeypot が乗っ取られた場合の被害範囲が広い
- Honeypot コンテナには `env_file: ../.env` で `.env` の中身がすべて渡されている（`docker/docker-compose.yml:118-119`）。`DB_PASSWORD` と `API_AUTH_PASSWORD` も含まれる。Honeypot が実際に使うのは `REDIS_*` と `HONEYPOT_*` だけ。
- Honeypot は `internal_net` で DB・Redis・API と同じネットワークにいる（audit の E2 / E3、`docs/security.md` の「第2層」）。
- Redis にはパスワードがかかっていない。
- そのため Honeypot を乗っ取った攻撃者は、次のことができる。
  - DB 全体を読み書きする（平文で保存している攻撃者のパスワードも含む）
  - 偽のイベントを Redis に投入して、ダッシュボードの内容を改ざんする
  - Redis のデータを消す
- D4（Redis / PostgreSQL をホストの `127.0.0.1` に公開している件）は「問題なし」と判断済み。本項はそれとは別で、Honeypot を入り口にした場合の経路である。
- 対策の例: Honeypot には必要な環境変数だけを渡す。Redis 専用のネットワークを作り、Honeypot はそこにだけ接続する。Redis にパスワード（`requirepass` または ACL）を設定する。
- **対応:**
  - Honeypot の `env_file` をやめ、Redis と Honeypot の設定だけを `environment` で渡すようにした（値は compose の変数展開で `docker/.env` から読む）。DB / API のパスワードは Honeypot に渡らない。
  - Redis と Honeypot だけがつながる `redis_net` を作り、Honeypot を `internal_net` から外した。Redis は `internal_net` にもつながり、Worker / API はそちらから接続する。
  - `REDIS_PASSWORD` を追加した。設定すると Redis の `requirepass` が有効になり、Worker / API / Honeypot は URL にパスワードを含めて接続する。接続 URL をログに出していた箇所（`event_queue.connected`）は、パスワードが漏れないよう出力をやめた。
  - 確認: E2E の構成で、Honeypot から `postgres`・`api`・`worker`・`frontend` には名前解決もできず、`redis` だけに届くこと、Honeypot の環境変数に `DB_*`・`API_*` が無いことを確かめた。
  - 残るリスク: Honeypot が掌握されると Redis のパスワードは渡る（Honeypot 自身が使うため）。偽のイベントの投入はできる。

### H3: コンテナごとのメモリ上限が無い
- `docker/docker-compose.yml` のどのサービスにも `mem_limit`（または `deploy.resources.limits`）が無い。
- H1 や M1 のように 1 つのコンテナがメモリを使い切ると、同じ EC2 上の全コンテナに加えて、管理用の sshd（2200）まで巻き込まれる可能性がある。
- 対策の例: 各サービスに `mem_limit` を設定し、Honeypot と Redis は特に小さめに抑える。
- **対応:** 全サービスに `mem_limit` を設定した（postgres 256m、redis 192m、honeypot 256m、worker 192m、api 256m、frontend 64m）。t3.micro（1 GB）を想定した値で、合計はメモリ量を超えるが、上限は「使ってよい最大値」なので常にその分を確保するわけではない。

## 中

### M1: 大量のアクセスでリソースを使い切られる
- Honeypot（SSH / HTTP とも）の同時接続数に上限が無い。HTTP は 1MB までの本文を同時に何本も読み込める（`MAX_BODY_SIZE`、`src/honeywatch/honeypot/http.py:94`）。
- Redis が止まっている間は、メモリ上に最大 1 万件のイベントを溜める（`MAX_BUFFER_SIZE`、`src/honeywatch/honeypot/base.py:18`）。1 件が最大で 8KB の本文とヘッダーなので、それだけで 100MB を超えることもある。
- `attack_events` テーブルには古いデータを消す仕組み（保持期間）が無いので、16GB のディスクはいずれ埋まる。
- 対策の例: 同時接続数の上限、送信元 IP ごとの記録レート制限、`attack_events` の保持期間とディスク使用量の監視。
- **対応:**
  - HTTP: 本文を同時に読み込むリクエストを 32 件（`MAX_CONCURRENT_BODY_READS`）までにし、1 件の読み込みを 10 秒（`BODY_READ_TIMEOUT`）で打ち切るようにした。枠が埋まっているときとタイムアウトしたときは、本文なし（`body_preview` なし）で記録を続ける。
  - SSH: 同時接続を 256 本（`MAX_CONCURRENT_CONNECTIONS`）までにし、超えた接続は記録せずにすぐ切断する。
  - メモリバッファ: 件数（1 万件）に加えて合計サイズ（32 MB、`MAX_BUFFER_BYTES`）の上限を設け、超えたら古いイベントから捨てる。
  - テスト: `tests/test_honeypot/test_resource_limits.py`
  - **未対応:** 送信元 IP ごとの記録レート制限は入れていない（観測データを捨てることになるため）。`attack_events` の保持期間（古いデータの削除）も入れていない。ディスク使用量は運用で監視する。

### M2: Honeypot コンテナが最小限の権限で動いていない
- 非 root ユーザーで動いているが、`docker/docker-compose.yml` で次のどれも設定されていない。
  - `read_only: true`（ホストキー用ボリュームなど、必要な場所だけ書き込み可にする）
  - `cap_drop: [ALL]`
  - `security_opt: [no-new-privileges:true]`
  - `pids_limit`
- 攻撃者に直接さらされているのは Honeypot なので、まずここに付けると効果が大きい。
- **対応:** Honeypot・Worker・API に `read_only: true`（`/tmp` は tmpfs）、`cap_drop: [ALL]`、`no-new-privileges:true`、`pids_limit: 128` を設定した。PostgreSQL・Redis・Dashboard（nginx）は起動時に権限を切り替えるため capability は外さず、`no-new-privileges:true` だけを設定した。読み取り専用で動かすため、Dockerfile に `PYTHONDONTWRITEBYTECODE=1` を追加した。

### M3: aiohttp 3.10.8 が古い（ツール未検証）
- インストールされている aiohttp は 3.10.8。インターネットに直接公開している HTTP Honeypot が使っている。
- 3.10.8 より後の版で、リクエストスマグリング（CVE-2024-52304 / CVE-2025-53643）などが修正されている。主に影響があるのは、C 拡張を使わない場合の解析処理。
- Starlette 0.38.6 にも既知の CVE があるが、API で使っていない機能（multipart のフォーム解析、FileResponse）のもので、API は `127.0.0.1` 限定のため影響は小さい。
- **注意:** 本項は知識にもとづく指摘で、`pip-audit` などのツールではまだ確認していない。
- **対応:** aiohttp を 3.10.8 → 3.14.5、fastapi を 0.115.0 → 0.168.0（Starlette 0.38.6 → 1.10.0）に更新した。いずれも PyPI の最新版。全テスト（ユニット・結合・E2E）が通ることを確認した。ただし `pip-audit` による脆弱性の確認はまだ行っていない。

### M4: ビルドの再現性（サプライチェーン）
- 次の 3 点で、ビルドのたびに中身が変わり得る。
  - `docker/Dockerfile` が `ghcr.io/astral-sh/uv:latest` を使っており、バージョンが固定されていない
  - `uv sync` に `--locked` が付いておらず、`uv.lock` どおりに入れることが保証されない
  - `docker/Dockerfile.frontend` が `npm ci` ではなく `npm install` を使っている
- **対応:** uv のイメージを `ghcr.io/astral-sh/uv:0.12.7` に固定し、`uv sync --locked` にした。フロントは `npm ci` にした。

## 低

### L1: API の `/docs` と `/openapi.json` が認証なしで見られる
- FastAPI の既定で有効になっている（`src/honeywatch/api/main.py:42`）。API は `127.0.0.1` 限定なので影響は小さい。
- **対応:** `/docs`・`/redoc`・`/openapi.json` は `ENVIRONMENT=development` のときだけ有効にした（本番は 404）。テスト: `tests/test_api/test_docs_exposure.py`

### L2: nginx にセキュリティ関連のヘッダーが無い
- `docker/nginx-frontend.conf` に CSP・`X-Frame-Options`・`X-Content-Type-Options` が無い。
- 認証情報は localStorage に保存しているため、XSS が 1 つでもあると盗まれる。
- ただし攻撃者が送ったデータは React が自動でエスケープしており、`dangerouslySetInnerHTML` や攻撃者のデータからリンクを作る箇所も無い。現時点で XSS の経路は見つかっていない。CSP は多層防御として有効。
- **対応:** `docker/nginx-security-headers.conf` を追加し、CSP（`script-src 'self'` など）・`X-Frame-Options: DENY`・`X-Content-Type-Options: nosniff`・`Referrer-Policy: no-referrer` を全レスポンスに付けた。nginx のバージョン表示も止めた（`server_tokens off`）。ビルド結果にインラインスクリプトや外部リソースが無いことを確認した。2026-12-13 にローカルの Docker 環境でダッシュボードをブラウザで開き、表示が正常なことを確認した。

### L3: Basic 認証に試行回数の制限が無い
- audit の E16 と同じ件。API は `127.0.0.1` 限定なので影響は小さい。
- **未対応**（対応しないと決定）。

### L4: フロントの開発用ツールに既知の脆弱性がある
- `npm audit` で cross-spawn・brace-expansion・@vitest/mocker などが出る。ビルド時に使うだけで、本番の配信には含まれない。
- 本番用の依存（`npm audit --omit=dev`）は 0 件。
- **対応:** vite を 8.4.2、vitest を 5.1.2、@vitejs/plugin-react を 6.3.1 に上げ、`npm audit` は 0 件になった。vitest 5 は Node 22.12 以上が必要なため、`docker/Dockerfile.frontend` のビルドイメージを `node:22-alpine` にした。

---

## 問題が無かった項目
- SQL インジェクション: ORM を使っている。SQL に文字列を直接埋めているのは `get_timeline` の `INTERVAL` 1 か所だけで、正規表現（`^(5m|15m|1h)$`）で検証した整数しか入らない。
- 送信元 IP の偽装: TCP 接続の相手先（`request.remote`）から取っており、`X-Forwarded-For` は信用していない。
- 認証の比較: `secrets.compare_digest` を使っている。
- パスワードはアプリのログに出ない。
- CORS は `localhost:3000` / `127.0.0.1:3000` に限定されている。
- `.env`・SSH ホストキー・`.mmdb` は git の管理対象に入っていない（`.gitignore`）。
- API の件数パラメータには上限がある（`per_page` / `limit` は最大 100）。
