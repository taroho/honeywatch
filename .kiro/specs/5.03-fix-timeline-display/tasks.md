# Implementation Plan: Attack Timeline の表示不具合の修正

- [x] 1. バックエンド: `fill_timeline_gaps` を追加し `get_timeline` の結果を補完する（Requirement 2）
- [x] 2. バックエンド: 月単位バケットを日本時間で区切る（Requirement 3.1）
- [x] 3. バックエンドのテスト: 補完の単体・プロパティテスト、実 PostgreSQL の結合テスト
- [x] 4. フロント: `timelineIntervalFor` と `useTimeline` の interval 自動選択（Requirement 1）
- [x] 5. フロント: 期間切り替え時に読み込み中へ戻す（Requirement 4）
- [x] 6. フロント: `formatTimelineLabel`（7d の日付つき、月は日本時間）（Requirement 3.2 / 5）
- [x] 7. フロントのテスト: `timeline.test.ts`、`useTimeline.test.tsx`
- [x] 8. spec 5.01 Requirement 4.2 に変更点を注記
- [x] 9. ブラウザでの表示確認（各期間でグラフが描かれ、ラベルが正しいこと）— 2026-12-13 にローカルの Docker 環境で確認
