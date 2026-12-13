# Requirements Document: port_scan が判定されない問題と、http_scan の大文字・小文字の問題の修正

## Introduction

2026-12-13 のローカル Docker でのブラックボックステストで、分類に次の 2 つの問題が見つかった
（`docs/known-issues.md` の D5・D12 も参照）。

- **port_scan が判定されない（Q4）:** port_scan は「同じ IP が時間窓内に異なるポート 3 つ以上（`min_distinct_ports: 3`）」で判定する。
  ところがホストの 80 と 8080 をどちらもコンテナの 8080 に転送しているため、80 宛ても `destination_port=8080` として記録され、
  記録される宛先ポートは 22 と 8080 の 2 種類しかない。そのため本番でも port_scan になることが無い。
- **http_scan が大文字・小文字を区別する（Q3）:** 応答側（`_determine_response`）はパスを小文字にして比べ、`/WP-LOGIN.PHP` にも
  管理画面として 401 を返す。一方、分類側（`_is_http_scan`）は大文字・小文字を区別するため suspicious_request になり、
  大文字にするだけで http_scan を避けられる。

## Requirements

### Requirement 1: 80 宛てと 8080 宛ての区別

1. THE HTTP_Honeypot SHALL 2 つ目の待ち受けポート（`HONEYPOT_HTTP_ALT_PORT`）が設定されている場合、主ポートと合わせて 2 つのポートで待ち受ける。
2. THE HTTP_Honeypot SHALL イベントの `destination_port` に、リクエストを受けた待ち受けポートに対応する外部公開ポートを記録する
   （主ポート → `HONEYPOT_HTTP_PUBLIC_PORT`、2 つ目 → `HONEYPOT_HTTP_ALT_PUBLIC_PORT`。公開ポートが無ければ待ち受けポートそのもの）。
3. WHEN 2 つ目の待ち受けポートが設定されていない, THE HTTP_Honeypot SHALL 従来どおり主ポートだけで待ち受ける。
4. THE docker-compose SHALL ホストの 80 をコンテナの 8081（2 つ目）に、ホストの 8080 をコンテナの 8080（主）に転送し、
   80 宛ては 80、8080 宛ては 8080 として記録する。
5. THE HTTP_Honeypot SHALL 応答の内容をポートによって変えない。

### Requirement 2: http_scan のパス判定

1. THE AttackClassifier SHALL http_scan のパス判定で大文字・小文字を区別しない（`config/detection_rules.yaml` の `http_scan.paths` との前方一致を、両方を小文字にして比べる）。

## 対象外

- 試行回数のカウント方法（Q2。同じ IP からの全イベントを数えている）は変更しない（2026-12-13 ユーザー判断で放置）。
- port_scan の閾値（`min_distinct_ports: 3`）は変更しない。
