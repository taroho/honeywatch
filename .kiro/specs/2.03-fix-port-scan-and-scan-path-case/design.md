# Design Document: port_scan が判定されない問題と、http_scan の大文字・小文字の問題の修正

## 80 宛てと 8080 宛ての区別

### 設定（`src/honeywatch/core/config.py`）
- `HoneypotSettings` に `http_alt_port: int | None`（既定 None）と `http_alt_public_port: int | None`（既定 None）を追加する。
- `http_listeners` プロパティ: 待ち受けポート → 記録する宛先ポート の dict を返す。
  - `{http_port: http_reported_port}` に、`http_alt_port` があれば `{http_alt_port: http_alt_public_port or http_alt_port}` を加える。
  - `http_alt_port` が主ポートと同じなら加えない（二重に待ち受けない）。

### Honeypot（`src/honeywatch/honeypot/http.py`）
- `start()` で `http_listeners` の各ポートに `web.TCPSite` を作る（同じ `AppRunner` を共有するので、ハンドラーも応答も共通）。
- `_destination_port(request)`: `transport.get_extra_info("sockname")` のポートを `http_listeners` で引き、記録する宛先ポートを返す。
  見つからなければ主ポートの公開ポートにする。
- `HTTPEventData` を作る 4 か所の `destination_port` を `_destination_port(request)` にする。

### docker-compose（`docker/docker-compose.yml`）
- honeypot の `environment` に `HONEYPOT_HTTP_ALT_PORT: "8081"` と `HONEYPOT_HTTP_ALT_PUBLIC_PORT: ${HONEYPOT_HTTP_ALT_PUBLIC_PORT:-80}` を追加する。
- ports を `0.0.0.0:80:8081` と `0.0.0.0:8080:8080` にする。
- E2E（`tests/e2e/docker-compose.e2e.yml`）は `127.0.0.1:18081:8081` を追加する。
- ホストの Security Group は変更不要（外から見たポートは 22 / 80 / 8080 のまま）。

## http_scan のパス判定（`src/honeywatch/detection/classifier.py`）
- `_is_http_scan` でパスとルールのパスを両方 `lower()` してから `startswith` で比べる。YAML は変更しない。

## テスト
- `tests/test_core/test_http_listeners.py`: 対応表（既定・公開ポート・2 つ目・主ポートと同じ値）
- `tests/test_honeypot/test_http_destination_port.py`: sockname ごとの記録、不明なポートのフォールバック、
  実際に 2 つのポートで待ち受けてそれぞれのポートで記録されること
- `tests/test_detection/test_classifier.py`: 大文字・混在のパスでも http_scan になる
