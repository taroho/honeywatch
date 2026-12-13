# Implementation Plan: イベント一覧のイベントタイプ絞り込みとリクエストデータ検索

- [x] 1. リポジトリに `event_type` と `q` の条件を追加（Requirement 1.1, 2.1〜2.4）
- [x] 2. API に `event_type` と `q` のパラメータを追加（Requirement 1.2, 2.5）
- [x] 3. Frontend の型・API クライアント・フィルタ UI を追加（Requirement 1.3, 1.4, 2.6, 3.2）
- [x] 4. テスト（API・実 PostgreSQL・Frontend）
- [x] 4.1 イベントタイプの一覧を `EventType`（StrEnum）に集約し、Honeypot・分類・API から参照。フロントとの一致をテストで確認
- [x] 5. ドキュメント（README の API 例、architecture）
- [ ] 6. ローカル Docker で api と frontend を作り直し、ブラウザで絞り込みと検索を確認
