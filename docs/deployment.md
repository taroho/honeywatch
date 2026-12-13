# Deployment

## 概要

HoneyWatch を AWS EC2 に単一インスタンス構成でデプロイし、実際の攻撃トラフィックを収集する手順です。開発時のローカル Docker Compose 構成をそのまま本番でも使用します。

## 最終構成

```
Cloud (AWS)
└── HoneyWatch 専用 EC2 (t3.micro / Ubuntu)
     ├── Honeypot コンテナ（外部公開: SSH 22, HTTP 80 / 8080）
     ├── Event Worker コンテナ
     ├── API コンテナ（管理用: 8000、127.0.0.1 のみ）
     ├── Dashboard コンテナ（管理用: 3000、127.0.0.1 のみ）
     ├── PostgreSQL コンテナ（内部のみ）
     └── Redis コンテナ（内部のみ）
```

## 事前準備

### AWS アカウント

1. AWS アカウントを作成
2. ルートアカウントに MFA を設定
3. IAM ユーザーを作成し、普段はそちらを使用
4. **予算アラートを設定**（AWS Budgets → $15 → メール通知）

### IAM セットアップ

ルートアカウントは封印し、日常操作は IAM ユーザーで行う。

**ユーザー構成:**

- EC2 を起動・管理するための管理用ユーザーを1つ作成する
- グループ（例: `honeywatch-admins`）を作り、ポリシーはグループにアタッチする
  （ユーザーへの直接アタッチより管理しやすい）

**アクセス設定:**

| 項目 | 設定 | 理由 |
|------|------|------|
| コンソールアクセス | 有効（パスワード + MFA） | ブラウザから操作 |
| MFA | 必須 | アカウント保護 |
| アクセスキー | **作らない** | EC2 操作はコンソールで完結。キーは漏洩リスクになるため必要時のみ発行 |

**権限（最小権限のカスタムポリシー）:**

EC2 の起動・停止・削除、Security Group、キーペアの管理に必要な操作のみを許可する。
以下のポリシーを作成してグループにアタッチする。

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "EC2ReadOnly",
      "Effect": "Allow",
      "Action": [
        "ec2:Describe*"
      ],
      "Resource": "*"
    },
    {
      "Sid": "EC2ManageInstances",
      "Effect": "Allow",
      "Action": [
        "ec2:RunInstances",
        "ec2:StartInstances",
        "ec2:StopInstances",
        "ec2:TerminateInstances",
        "ec2:RebootInstances"
      ],
      "Resource": "*"
    },
    {
      "Sid": "EC2ManageNetworkAndKeys",
      "Effect": "Allow",
      "Action": [
        "ec2:CreateSecurityGroup",
        "ec2:DeleteSecurityGroup",
        "ec2:AuthorizeSecurityGroupIngress",
        "ec2:RevokeSecurityGroupIngress",
        "ec2:CreateKeyPair",
        "ec2:DeleteKeyPair",
        "ec2:CreateTags"
      ],
      "Resource": "*"
    }
  ]
}
```

- `ec2:Describe*` は読み取り専用でリソース指定不可のため `*` とする（AWS 仕様）
- 変更系は本プロジェクトで使う操作のみに限定
- さらに絞る場合はリージョン条件（`aws:RequestedRegion`）やタグ条件を追加できる

本プロジェクトは EC2 の操作だけで完結するため、CLI（aws コマンド）を使わないなら
アクセスキーは不要。CLI が必要になった時点で、必要な権限のキーを発行する。

### 管理接続（SSH + Session Manager の併用）

EC2 への管理接続は SSH と AWS Systems Manager (SSM) Session Manager を併用する。
2つは独立しているため両方有効にでき、片方が使えないときの保険になる。

| 手段 | 用途 |
|------|------|
| SSH（22番） | ファイル転送（scp）、SSH トンネル（Dashboard 閲覧の `-L`）、通常操作 |
| Session Manager | 22番を絞っていても接続可能。IP 変動時や SSH 不調時の予備経路。ブラウザから接続でき、監査ログも残る |

**Session Manager の有効化:**

これは IAM ユーザーではなく、**EC2 インスタンスに付けるロール**に設定する。

1. IAM → ロール → EC2 用のロールを作成
2. マネージドポリシー `AmazonSSMManagedInstanceCore` をアタッチ
3. そのロールを EC2 インスタンスにアタッチ
   （EC2 → インスタンス → アクション → セキュリティ → IAM ロールを変更）

Ubuntu 22.04 の AWS 公式 AMI には SSM エージェントがプリインストール済みのため、
追加インストールは不要。設定後、EC2 コンソールの「接続」→「Session Manager」で接続できる。

Session Manager が使えるようになれば、将来的に SSH（22番）を Security Group から
閉じて攻撃面をさらに減らすこともできる（ただし SSH トンネルでの Dashboard 閲覧は
使えなくなるため、運用方法に応じて判断する）。

### 想定コスト

| 項目 | 月額目安 |
|------|---------|
| EC2 t3.micro | 約 $8〜10 |
| EBS 8GB | 約 $0.8 |
| ネットワーク受信 | 無料 |
| ネットワーク送信 | ほぼ無料（100GB まで無料枠） |
| **合計** | **約 $10（約1,500円）** |

データ収集が終わったらインスタンスを停止すれば課金も止まる。

## デプロイ手順

### 1. EC2 インスタンスの起動

- AMI: Ubuntu Server 22.04 LTS
- インスタンスタイプ: t3.micro
- ストレージ: 16GB gp3
- キーペア: 新規作成してローカルに保存（管理 SSH 用）

### 2. Security Group の設定

**重要: ポートごとにアクセス範囲を厳密に分ける。**

| タイプ | ポート | ソース | 用途 |
|-------|-------|--------|------|
| SSH | 22 | 0.0.0.0/0 | SSH Honeypot（攻撃者に公開。コンテナの 2222 に転送） |
| HTTP | 80 | 0.0.0.0/0 | HTTP Honeypot（攻撃者に公開。コンテナの 8080 に転送） |
| Custom TCP | 8080 | 0.0.0.0/0 | HTTP Honeypot（攻撃者に公開） |
| Custom TCP | 2200 | 自分の IP/32 | 管理 SSH（OS の sshd を 2200 に移動） |

**注意:**
- 22番は SSH Honeypot（攻撃者に公開）。本物の管理 SSH は 2200番に移動する
- 管理 SSH（2200）は必ず自分の IP のみに制限する
- API（8000）と Dashboard（3000）は compose で `127.0.0.1` にしかバインドしていないため、Security Group を開けても外部からは届かない。SG にルールは不要で、管理 SSH（2200）のトンネル経由でアクセスする（「7. 動作確認」参照）
- OS の sshd を 2200 に移す手順は「初期セットアップ」を参照
- 管理接続コマンドは `ssh -p 2200 -i <キー>.pem ubuntu@<IP>` になる
- ※ 5555 等の非標準ポートは一部ネットワークで outbound が塞がれることがある。2200 は比較的通りやすい

### 3. サーバーへの初期セットアップ

管理 SSH でログイン後:

```bash
# システム更新
sudo apt update && sudo apt upgrade -y

# Docker インストール
sudo apt install -y docker.io docker-compose-v2
sudo systemctl enable --now docker

# 現在のユーザーを docker グループに追加
sudo usermod -aG docker $USER
# 再ログインして反映
exit
```

### 4. コードの配置

```bash
# リポジトリをクローン（または scp で転送）
git clone <リポジトリURL> honeywatch
cd honeywatch
```

Git 操作を避ける場合はローカルから scp で転送:

```bash
# ローカルマシンで実行
scp -P 2200 -i <キーペア>.pem -r ./honeywatch ubuntu@<EC2のIP>:~/
```

### 5. 環境変数の設定

```bash
cp .env.example .env
nano .env
```

**本番で必ず変更する項目:**

```bash
ENVIRONMENT=production
LOG_LEVEL=INFO

# API 認証情報は必ず強力なものに変更
API_AUTH_USER=<任意のユーザー名>
API_AUTH_PASSWORD=<強力なパスワード>

# DB パスワードも変更推奨
DB_PASSWORD=<強力なパスワード>

# Redis のパスワード（requirepass）。設定すると Redis がパスワード認証を有効にする
REDIS_PASSWORD=<強力なパスワード>
```

**Honeypot に渡る環境変数:** Honeypot コンテナは `.env` を丸ごと読まず、
`docker-compose.yml` の honeypot の `environment` に書いた変数（Redis と Honeypot の設定）だけを、
compose の変数展開で `docker/.env`（ルートの `.env` へのシンボリックリンク、「6. 起動」参照）から受け取る。
DB や API のパスワードは Honeypot には渡らない。

**パスワード生成の注意:**

`/` `+` `=` `@` などの記号は DB 接続 URL で誤解釈される場合があるため、
英数字のみのパスワードを使う（`openssl rand -hex 16` で生成できる）。

```bash
openssl rand -hex 16   # 英数字32文字のパスワードを生成
```

### 6. 起動

```bash
cd docker

# compose の変数展開（${DB_PASSWORD} 等）がルートの .env を読めるように
# docker/ 内に .env のシンボリックリンクを作る（初回のみ）
ln -sf ../.env .env

docker compose up --build -d

# マイグレーション実行（001: attack_events テーブル、002: attack_type/severity カラム）
docker compose exec api alembic upgrade head

# 状態確認
docker compose ps
docker compose logs -f
```

新規デプロイの場合は上記のマイグレーションだけでよい（既存データがないため backfill は不要）。

すでに Phase 1 時代のデータが入った環境をアップグレードする場合のみ、
未分類イベントを遡って分類するために backfill を実行する:

```bash
# 既存の未分類イベントに attack_type / severity を付与する
docker compose exec worker python -m honeywatch.detection.backfill
```

### 6.5. GeoIP データベースの配置（Phase 3・任意）

攻撃元の国・都市・座標を解決する GeoIP 機能を使う場合は、MaxMind の
GeoLite2 データベース（.mmdb）を配置する。**未配置でもシステムは動作する**
（GeoIP が未ロード状態になり、地理情報は未解決のまま収集・表示を継続する）。

本機能は地理情報を DB に保存せず、API リクエストのたびに送信元 IP を都度解決する
オンザフライ方式で動作する。DB スキーマ変更・マイグレーション・backfill は不要で、
過去に収集したイベントも記録時期に関わらず要求のたびに解決されるため、
配置さえすれば新規・既存を問わず地理情報が付与される。

.mmdb はライセンス上リポジトリに含めていないため、各自で取得・配置する。

**取得手順:**

1. [MaxMind](https://www.maxmind.com/en/geolite2/signup) で無償アカウントを作成
2. GeoLite2 City（`GeoLite2-City.mmdb`）をダウンロード
3. サーバー上の `data/geoip/` に配置する

```bash
# ローカルからサーバーへ転送する例（scp）
scp -P 2200 -i <キーペア>.pem GeoLite2-City.mmdb ubuntu@<EC2のIP>:~/honeywatch/data/geoip/
```

詳細なセットアップ手順（ライセンスキーの発行方法等）は [docs/geoip-setup.md](./geoip-setup.md) も参照。

配置後、API サーバーを再起動すると起動時（lifespan）に .mmdb が読み込まれる。

```bash
cd docker
docker compose restart api
# GeoIP データベースの読み込み成功を示すログが出れば OK
docker compose logs api | grep -i geoip
```

`.env` の設定（デフォルトのままで動作する）:

```bash
GEOIP_ENABLED=true
GEOIP_DATABASE_PATH=data/geoip/GeoLite2-City.mmdb
GEOIP_CACHE_SIZE=10000
```

### 7. 動作確認

```bash
# ヘルスチェック（EC2 内から）
curl http://localhost:8000/api/v1/health
```

Dashboard は SSH ポートフォワーディング経由でアクセスするのが安全:

```bash
# ローカルマシンで実行（管理 SSH 2200 経由で 3000 と 8000 をトンネル）
ssh -p 2200 -i <キーペア>.pem -L 3000:localhost:3000 -L 8000:localhost:8000 ubuntu@<EC2のIP>
```

その後ローカルブラウザで http://localhost:3000 を開く。

## アップデート手順（既存環境への反映）

すでに動いている環境に新しいバージョンを反映するときの手順。Honeypot が止まっている間の攻撃は記録されないため、
ビルドを先に済ませてから作り直し、停止時間を短くする。

### 1. ローカルでテストして commit・push する

デプロイする版を確定させる（後で「どの版を入れたか」が分かるようにするため）。先にローカルで全テストを通しておく。

```bash
uv run pytest                 # ユニット + 結合テスト（Docker が必要）
uv run pytest -m e2e          # Docker Compose で全サービスを起動する E2E
uv run mypy src/
cd frontend && npm test && npm run build && cd ..
```

テストが通ったら commit し、EC2 で `git pull` するならリモートに push しておく。

### 2. バックアップを取る（EC2 上）

```bash
mkdir -p ~/backup && chmod 700 ~/backup
cd ~/honeywatch
git rev-parse HEAD > ~/backup/deployed-commit.txt     # 今動いている版
cp .env ~/backup/env-$(date +%F)
cd docker
docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > ~/backup/honeywatch-$(date +%F).dump
chmod 600 ~/backup/*

# 今のイメージに別名を付けておく（問題が出たとき、ビルドし直さずに戻せる）
for s in honeypot worker api frontend; do
  docker tag honeywatch-$s:latest honeywatch-$s:before-$(date +%F)
done
```

ダンプには攻撃者のパスワードが平文で入っている。`~/backup` は自分だけが読める権限のままにし、不用意にダウンロードしない。

続けて、AWS コンソールで EBS スナップショットを作る（EC2 → Elastic Block Store → ボリューム → ルートボリュームを選択 →
アクション → スナップショットの作成。説明は「before update YYYY-MM-DD」など）。作成開始時点の状態が保存されるので、
完了を待たずに次へ進んでよい。

### 3. コードを更新する

```bash
cd ~/honeywatch
git pull        # scp で配置している場合は、ローカルから転送し直す
```

### 4. 事前確認

```bash
cd ~/honeywatch/docker

# docker/.env が ../.env へのシンボリックリンクか（Redis と Honeypot はここから設定を読む）
ls -l .env                                        # → .env -> ../.env

# Redis のパスワードが compose に渡っているか（パスワード自体は表示しない。0 なら OK）
docker compose config | grep -c 'REDIS_PASSWORD: ""'

# 本番の設定か（1 なら OK。development のままだとログが JSON にならず、API の /docs も公開される）
grep -c '^ENVIRONMENT=production' ../.env

# メモリとスワップの空き
free -m

# ディスクの空き（新しいイメージのビルドと、手順 2 で別名を付けた古いイメージの両方が載る）
df -h /
docker system df
```

- **`docker/.env` のリンクは必須。** Redis と Honeypot は `docker/.env` から、Worker と API は `../.env` から
  `REDIS_PASSWORD` を読む。リンクが無いと Redis はパスワードなしで起動し、パスワードを送る Worker / API が接続に失敗して、
  イベントが DB に保存されなくなる。リンクが無ければ `ln -sf ../.env .env` で作る。
- **スワップ:** t3.micro（1 GB）で、動いているコンテナと並行してフロントエンド（Node 22・Vite）をビルドすると、
  メモリ不足でビルドが失敗したり、コンテナが OOM killer で止められたりすることがある。スワップが無ければ一時的に作る:

  ```bash
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
  sudo mkswap /swapfile && sudo swapon /swapfile
  # 作業後に外す場合: sudo swapoff /swapfile && sudo rm /swapfile
  ```

- **ディスク:** ルートボリューム（16 GB）の空きが 3 GB を切っていたら、先に不要なものを消す（古い `before-<日付>` のイメージなど）。
  ビルドの途中でディスクが尽きると、Postgres も書き込めなくなる。

### 5. ビルドして作り直す

```bash
cd ~/honeywatch/docker
docker compose build              # 先にビルドだけ済ませる（この間も今のコンテナは動き続ける）
docker compose up -d              # 変更のあったコンテナだけ作り直す

# マイグレーションがある版の場合のみ（無ければ「Already at head」相当で何もしない）
docker compose exec api alembic upgrade head
```

作り直しの数秒〜数十秒は攻撃を記録できない。Redis を作り直す版では、その間に古い Honeypot がメモリに溜めた
イベントは、Honeypot の停止とともに失われる（停止時にバッファを書き出さないため）。数件程度で、観測上の影響は小さい。

### 6. 動作確認

```bash
**EC2 上で:**

```bash
cd ~/honeywatch/docker
docker compose ps                                     # 全コンテナが Up / healthy。honeypot は 0.0.0.0:22->2222、:80->8081、:8080->8080
curl -s http://localhost:8000/api/v1/health; echo     # → "status":"healthy"（DB・Redis とも up）
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:3000/api/v1/health   # → 200（Dashboard の nginx 経由でも API に届く）
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8000/docs             # → 404（本番では API ドキュメントを出さない）
docker compose logs --since 5m honeypot worker api | grep -iE "traceback|\[error"  # エラーが出ていないか

# Redis がパスワード無しを拒否するか（NOAUTH なら OK）
docker compose exec redis redis-cli ping

# Redis の処理待ちが溜まっていないか（数分おいて 0 付近なら OK）
docker compose exec redis sh -c '[ -z "$REDIS_PASSWORD" ] || export REDISCLI_AUTH="$REDIS_PASSWORD"; redis-cli xpending honeywatch:events honeywatch-workers' | head -1
```

**ローカル（自分の PC）から:**

```bash
# Honeypot が外から届くか
ssh -p 22 -o PreferredAuthentications=none -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null test@<EC2のIP>
# → Permission denied（Honeypot が応答している。Honeypot の鍵を known_hosts に残さない）
curl -s -o /dev/null -w "%{http_code}\n" http://<EC2のIP>/          # → 200
curl -s -o /dev/null -w "%{http_code}\n" http://<EC2のIP>:8080/     # → 200

# API・Dashboard・DB が外から届かないか（どれもタイムアウトか接続拒否なら OK）
curl -s -m 5 http://<EC2のIP>:8000/api/v1/health; echo "exit=$?"
curl -s -m 5 http://<EC2のIP>:3000/; echo "exit=$?"
```

最後に、管理 SSH のトンネル経由で Dashboard を開き、グラフ・地図・Timeline・イベント一覧（絞り込みと検索）が表示されること、
新しい攻撃イベントが記録され続けていることを確認する。

### 7. 問題が起きたときの戻し方

1. **まず試すこと:** 別名を付けたイメージに戻す。データのボリュームは残っているので、たいていはこれで戻る。

   ```bash
   cd ~/honeywatch && git checkout $(cat ~/backup/deployed-commit.txt)
   cp ~/backup/env-<日付> .env
   for s in honeypot worker api frontend; do
     docker tag honeywatch-$s:before-<日付> honeywatch-$s:latest
   done
   cd docker && docker compose up -d
   ```

   `git checkout <commit>` の後は特定の版に固定された状態（detached HEAD）になる。直した版を入れ直すときは、
   先に `git checkout main` に戻してから `git pull` する。

2. **DB が壊れた場合:** `pg_restore` でダンプから戻す。
3. **それでも駄目な場合:** EC2 の「インスタンス → アクション → モニタリングとトラブルシューティング →
   ルートボリュームを置き換え」で、手順 2 の EBS スナップショットを指定する（インスタンス ID・IP・Security Group はそのまま）。

1 週間ほど問題なく動いたら、EBS スナップショットと別名のイメージ（`docker image rm honeywatch-<サービス>:before-<日付>`）は削除してよい。

### 2026-12-13 の版を反映するときの注意

対象: セキュリティ精査の修正（H1〜L4、L3 以外）、Timeline の修正（spec 5.03）、port_scan と http_scan の修正（spec 2.03）、
クエリ文字列の記録（spec 7.03）、イベント一覧の絞り込みと検索（spec 8）、Dashboard の API プロキシの修正（spec 1.01）。

- **`.env` に `REDIS_PASSWORD` を追加する**（`openssl rand -hex 16` で生成）。手順 4 のリンク確認を必ず行う。
- **全コンテナが作り直される。** ネットワーク構成（Honeypot は `honeypot_net` と `redis_net` のみ）が変わったため。
- **Security Group の変更は不要。** 外から見たポートは 22 / 80 / 8080 のまま。コンテナ内では 80 宛てを 8081、
  8080 宛てを 8080 で受けるようになった。
- **SSH のホスト鍵は変わらない**（ボリューム `ssh_host_keys` に保存しているため）。
- **マイグレーションは無い**（最新は 002 のまま）。
- **Worker の起動時に、Redis に溜まっている処理済み（DB に保存済み）のイベントが一度に削除される。**
  データは DB にあるので失われない。処理待ちのイベントがあれば読み直して保存する（保存済みのものは Dead Letter に移るだけ）。
- **記録と分類の変化**（過去のデータは書き換わらない）:
  - 80 宛てのアクセスは `destination_port=80` として記録される（これまでは 8080）。
  - クエリ文字列（`?` より後ろ）が `raw_data.query` に記録され、Command Injection の判定にも使われる。
  - 22・80・8080 のすべてに来た IP からの HTTP アクセスは、http_scan ではなく port_scan と判定される（port_scan の方が優先順位が上）。
  - `/WP-ADMIN/` のように大文字のパスも http_scan と判定される。
- **`ENVIRONMENT=production` なら API の `/docs` は 404 になる**（開発環境だけ有効）。
- **イベント一覧に、イベントタイプの絞り込みとリクエストデータの検索が増える。** 検索はインデックスを使わず全行を走査するので、
  件数が多いと数秒かかることがある（期間やイベントタイプと組み合わせると速くなる）。
- **これ以降は api だけを作り直しても Dashboard は 502 にならない**（spec 1.01。nginx がリクエストごとに API の IP を引き直す）。

## 運用

### データ収集

デプロイ後は放置するだけで攻撃ログが貯まる。SSH ポートは数分以内に Brute Force を受け始める。

```bash
# 収集状況の確認
curl -u <user>:<pass> http://localhost:8000/api/v1/dashboard/summary

# 攻撃分類の確認（Phase 2）
curl -u <user>:<pass> "http://localhost:8000/api/v1/analysis/attack-types?period=24h"
curl -u <user>:<pass> "http://localhost:8000/api/v1/analysis/risk-ranking?period=24h"

# 地理分析の確認（Phase 3・GeoIP 配置時）
# 国別集計（期間は start/end を ISO 8601 で指定。省略時は全期間）
curl -u <user>:<pass> "http://localhost:8000/api/v1/geo/country-summary"
# Top IP に地理情報を付与して取得
curl -u <user>:<pass> "http://localhost:8000/api/v1/geo/top-ips?period=24h"
# 個別 IP の地理情報を取得
curl -u <user>:<pass> "http://localhost:8000/api/v1/geo/ips/<IP>"
```

Dashboard 下部の「Detection Analysis」セクションで、攻撃タイプ別集計・Severity 内訳・
Risk ランキングが確認できる。データが貯まってきたら `config/detection_rules.yaml` の
閾値を実際の攻撃分布に合わせて調整する。

### 停止・再開

```bash
# 停止（データは保持される）
docker compose down

# インスタンス自体を停止（課金を止める）
# → AWS コンソールから「インスタンスを停止」

# 再開
docker compose up -d
```

### ログのバックアップ

```bash
# PostgreSQL のダンプを取得
docker compose exec postgres pg_dump -U honeywatch honeywatch > backup_$(date +%Y%m%d).sql
```

### ディスク管理（長期放置時）

Docker のコンテナログは docker-compose.yml でローテーション設定済み
（各コンテナ最大 10MB × 3世代 = 30MB）。長期放置してもログでディスクが
溢れることはない。攻撃データ（DB）は数年分の余裕があるため当面問題ない。

ディスク使用量を確認したい場合:

```bash
# ディスク全体の空き
df -h /

# Docker が使っている容量の内訳
docker system df
```

ディスクが逼迫してきたら、未使用イメージ・ビルドキャッシュを掃除する:

```bash
docker system prune -af
docker builder prune -af
```

## セキュリティチェックリスト

デプロイ前に確認する:

- [ ] Security Group で 22 / 80 / 8080（Honeypot）を全開放し、管理 SSH の 2200 を自分の IP のみに制限した
- [ ] Security Group に 8000 / 3000 のルールを作っていない（127.0.0.1 バインドのため不要）
- [ ] `.env` の `API_AUTH_PASSWORD` を強力なものに変更した
- [ ] `.env` の `DB_PASSWORD` を変更した
- [ ] `.env` の `REDIS_PASSWORD` を設定した
- [ ] `docker/.env` が `../.env` へのシンボリックリンクになっている（Honeypot の設定と各パスワードは compose の変数展開で読む）
- [ ] ルートアカウントに MFA を設定した
- [ ] 予算アラートを設定した
- [ ] Dashboard は直接公開せず SSH トンネル経由でアクセスする

## トラブルシューティング

| 症状 | 確認事項 |
|------|---------|
| Honeypot に接続できない | Security Group で 22 / 80 / 8080 が開いているか |
| Dashboard が見れない | 管理 SSH（2200）のトンネルが張れているか（`ssh -p 2200 -L 3000:localhost:3000 -L 8000:localhost:8000 ...`） |
| Dashboard で API の取得が失敗する（`/api/*` が 502、API 単体の `/api/v1/health` は healthy） | frontend の nginx が API の古い IP を使っている。修正 spec 1.01 より前の版で api だけを作り直すと起きる。`docker compose restart frontend` で直る |
| コンテナが起動しない | `docker compose logs <サービス名>` でエラー確認 |
| DB 接続エラー | `docker compose ps` で postgres が healthy か確認 |
| Worker / API が Redis に接続できない（`AUTH` や `NOAUTH` のエラー） | `docker/.env` が `../.env` へのシンボリックリンクか、`.env` の `REDIS_PASSWORD` を変えた後に redis も作り直したか（`docker compose up -d redis worker api honeypot`） |
| ビルド中に固まる・コンテナが落ちる | メモリ不足。`free -m` で確認し、スワップを作る（「アップデート手順」の 4 参照） |
