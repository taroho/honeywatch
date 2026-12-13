# Implementation Plan: HTTP のクエリ文字列が記録されない問題の修正

- [x] 1. `HTTPEventData` に `query` を追加（Requirement 1）
- [x] 2. `_raw_query` を追加し、HTTP イベントの 4 か所で記録（Requirement 1）
- [x] 3. 分類の検査対象に `query`（そのまま・デコード後）を追加（Requirement 2）
- [x] 4. テスト（記録・分類）
- [x] 5. `docs/architecture.md` の収集データの表に `query` を追加
- [x] 6. ローカル Docker でブラックボックステストを再実行し、クエリが記録・分類されることを確認 — 2026-12-13 確認（HTTP 85 件すべてに query が入り、`/shell?...;wget ...` が command_injection / HIGH になった）
