# Implementation Plan: Dashboard の /api が 502 になる問題の修正

- [x] 1. 応急処置: ローカルの frontend を再起動（2026-12-13）
- [x] 2. nginx の `/api/` をリクエスト時に名前解決する形に変更（Requirement 1）
- [x] 3. E2E に Dashboard 経由の API 到達テストを追加
- [x] 4. `docs/deployment.md` のトラブルシューティングに追記
- [x] 5. ローカル Docker で確認（api 停止中は `could not be resolved`、再開後は frontend を再起動せずに 200）
