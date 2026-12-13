# Design Document: Dashboard の /api が 502 になる問題の修正

## nginx（`docker/nginx-frontend.conf`）

```nginx
location /api/ {
    resolver 127.0.0.11 valid=10s ipv6=off;
    set $api_upstream http://honeywatch-api:8000;
    proxy_pass $api_upstream;
    ...
}
```

- `proxy_pass` に変数を使うと、nginx は起動時ではなくリクエスト時に `resolver` で名前解決する。
- `127.0.0.11` は Docker のユーザー定義ネットワークの内部 DNS。`valid=10s` で解決結果を 10 秒だけキャッシュする。
- URI を付けない `proxy_pass` なので、リクエストのパスとクエリはそのまま転送される（変更前と同じ）。
- E2E の compose も `honeywatch-api` のエイリアスを持っているので、そのまま動く。

## テスト

- E2E（`tests/e2e/test_compose.py`）に、Dashboard 経由の `/api/v1/health` が 200 になるテストを追加する
  （それまでは Dashboard の HTML しか確かめておらず、プロキシ経路は未テストだった）。
- 手動確認: api を止めると nginx のログに `could not be resolved` が出て（リクエスト時に名前解決している証拠）、
  api を再開すると frontend を再起動せずに 200 に戻る。
