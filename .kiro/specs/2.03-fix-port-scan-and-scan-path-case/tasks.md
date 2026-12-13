# Implementation Plan: port_scan が判定されない問題と、http_scan の大文字・小文字の問題の修正

- [x] 1. `HoneypotSettings` に `http_alt_port` / `http_alt_public_port` / `http_listeners` を追加（Requirement 1）
- [x] 2. HTTP Honeypot を複数ポートで待ち受け、受けたポートごとに `destination_port` を記録（Requirement 1）
- [x] 3. docker-compose の ports と environment を変更（ホスト 80 → コンテナ 8081）、E2E の上書きにも追加（Requirement 1.4）
- [x] 4. `_is_http_scan` を大文字・小文字を区別しない比較に変更（Requirement 2）
- [x] 5. テスト（設定・宛先ポート・実サーバーでの 2 ポート待ち受け・分類）
- [x] 6. ドキュメント（known-issues の D5・D12、architecture、security、README、steering、CLAUDE.md、memo）を更新
- [x] 7. ローカル Docker で、80 / 8080 宛てがそれぞれ記録され、22・80・8080 に来た IP が port_scan になることを確認 — 2026-12-13 確認（80 宛ては dport=80、8080 宛ては 8080、`/WP-ADMIN/` は http_scan、3 ポート目以降は port_scan / MEDIUM）
