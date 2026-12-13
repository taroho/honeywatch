# Requirements Document: Dashboard の /api が 502 になる問題の修正

## Introduction

2026-12-13 にローカルで api コンテナだけを作り直したところ、API 自体は healthy なのに、Dashboard（frontend の nginx）経由の
`/api/*` がすべて 502 になった。

原因: `docker/nginx-frontend.conf` の `proxy_pass http://honeywatch-api:8000;` は nginx の起動時に一度だけ名前解決し、
その IP を使い続ける。api コンテナを作り直して IP が変わると、nginx は古い IP に接続し続け、`Connection refused` になる。
frontend も一緒に作り直したときは nginx が起動し直すので起きない。

デプロイ手順の `docker compose up -d` は変更のあったコンテナだけを作り直すため、api だけが変わる版を本番に反映すると、
本番でも同じ問題が起きる。

## Requirements

### Requirement 1

1. THE Frontend_Nginx SHALL `/api/` の転送先（`honeywatch-api`）を、リクエストごとに Docker の内部 DNS で名前解決する（キャッシュは最大 10 秒）。
2. WHEN api コンテナが作り直されて IP が変わった, THE Frontend_Nginx SHALL frontend を再起動しなくても新しい IP に転送する。
3. THE Frontend_Nginx SHALL リクエストのパスとクエリを、これまでどおりそのまま転送する。
