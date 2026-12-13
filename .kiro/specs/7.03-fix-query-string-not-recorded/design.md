# Design Document: HTTP のクエリ文字列が記録されない問題の修正

## 記録（`src/honeywatch/honeypot/http.py`、`src/honeywatch/collector/events.py`）

- `HTTPEventData` に `query: str | None`（既定 None）を追加する。`raw_data` は JSON 型の列で、キーを追加してもマイグレーションは不要。
- `_raw_query(request)` で `request.raw_path.partition("?")` の後ろを取り出す。
  - `request.rel_url.raw_query_string`（yarl）は使わない。`%3d` → `%3D`、`%2F` → `/` のように正規化され、
    送られてきたままの形にならないため（テストで確認）。
- `HTTPEventData` を作る 4 か所（全リクエスト、`/login` の GET・POST・405）すべてで `query` を渡す。

## 分類（`src/honeywatch/detection/classifier.py`）

- `_is_command_injection` の検査対象に `query` と `unquote_plus(query)` を加える。
  パターン（`config/detection_rules.yaml`）は変えない。

## 表示

- Dashboard のイベント詳細は `raw_data` を JSON のまま表示するので、フロントの変更は不要。

## テスト

- `tests/test_honeypot/test_http_login_handler.py`: 送られてきたままの記録（`%AD`・小文字の `%3d` を保持）、
  クエリなしは None、`/login` の GET・POST でも記録
- `tests/test_detection/test_classifier.py`: クエリ内のコマンド、URL エンコードされたクエリ、無害なクエリ
