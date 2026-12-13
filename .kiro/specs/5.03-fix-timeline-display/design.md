# Design Document: Attack Timeline の表示不具合の修正

## バックエンド（`src/honeywatch/db/repositories/attack.py`）

- **T2:** `get_timeline` の集計結果を `fill_timeline_gaps(rows, since, until, interval_minutes)` に通し、
  範囲内の全区間を返す。区間の開始時刻は SQL のバケットと同じ規則で Python 側でも計算する
  （`_bucket_start` / `_next_bucket`）。
  - 5m / 15m: `date_bin` の起点（2000-01-01 00:00 UTC）は分の倍数に揃っているため、UTC の分を間隔で切り捨てる
  - 1h: UTC の時で切り捨てる
  - 月: 日本時間の月初 00:00
  - 区間数の上限 `MAX_TIMELINE_BUCKETS = 10_000`。超えたら補完しない（不正な組み合わせによる肥大化を防ぐ）
  - SQL の `generate_series` ではなく Python で補完するのは、月単位の日本時間の区切りと区間数の上限を
    1 か所で扱えるため
- **T3:** 月単位バケットを `date_trunc('month', timestamp, 'Asia/Tokyo')`（PostgreSQL 12 以上の 3 引数形式）にする。
  定数 `TIMELINE_MONTH_TZ = "Asia/Tokyo"`。

ルート（`api/routes/dashboard.py`）は変更しない。

## フロントエンド

- **T1:** `utils/timeline.ts` の `timelineIntervalFor(period)`（`1h` → `5m`、`6h` → `15m`、それ以外 → `1h`）。
  `useTimeline(period, interval?)` は interval 省略時にこれを使う。
- **T4:** `useTimeline` の effect の先頭で `setLoading(true)` と `setData([])` を行う（30 秒ごとの再取得では行わない）。
- **T5 / T3:** `utils/timeline.ts` の `formatTimelineLabel(timestamp, period)`。
  - `1y` / `all`: 日本時間の `YYYY/MM`（`Intl.DateTimeFormat` の `timeZone: "Asia/Tokyo"`）
  - `7d`: `MM/DD HH:mm`（ブラウザのローカル時刻）
  - それ以外: `HH:mm`
  `AttackTimeline` はこの関数で横軸とツールチップのラベルを作る。

## テスト

- `tests/test_db/test_timeline_fill.py`: 補完の単体テストと Hypothesis のプロパティ
  （区間が since〜until を隙間なく等間隔で覆う、件数の合計が保たれる）
- `tests/integration/test_repository_and_context.py`: 実 PostgreSQL で 0 件区間の補完と日本時間の月境界
- `frontend/src/utils/timeline.test.ts`、`frontend/src/hooks/useTimeline.test.tsx`
