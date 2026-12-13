# Design Document: イベント一覧のイベントタイプ絞り込みとリクエストデータ検索

## イベントタイプの定義（`src/honeywatch/collector/events.py`）

- `EventType`（`StrEnum`）にイベントタイプの一覧を 1 か所で定義する。Honeypot（イベントを作る側）・分類・API がこれを参照する。
  `StrEnum` なので `AttackEvent.event_type`（str）にそのまま渡せ、記録される値は文字列のまま変わらない。
- DB のマスタテーブルにはしない。Honeypot は DB に届かないネットワーク構成で、足し忘れると Worker の保存が外部キー違反で
  失敗しイベントが Dead Letter に回るため。種類を増やすには Honeypot のコード変更が必ず要るので、マスタにしても手間は減らない。
- フロントは日本語ラベルが要るため、選択肢（`EVENT_TYPE_OPTIONS`）と型（`EventType`）を別に持つ。
  食い違いは `tests/test_collector/test_event_type.py` が検出する。

## API（`src/honeywatch/api/routes/attacks.py`）

- `event_type: EventType | None`（それ以外の値は FastAPI が 422 を返す）と `q: str | None`（`max_length=200`）を追加する。
- `q` は前後の空白を除き、空なら None にしてリポジトリへ渡す。

## リポジトリ（`AttackEventRepository.list_events`）

- 条件をリストにまとめ、一覧と件数の両方のクエリに同じ条件を付ける。
- `event_type`: `event_type = :event_type`
- `q`:

  ```sql
  CAST(jsonb_path_query_array(
         CAST(raw_data AS JSONB),
         'strict $.** ? (@.type() == "string" || @.type() == "number")'::jsonpath
       ) AS TEXT) ILIKE '%<エスケープ済み q>%' ESCAPE '\'
  ```

  - `raw_data` 列は JSON 型なので JSONB に変換してから SQL/JSON パスを当てる。
  - パスで入れ子を含むすべての文字列と数値を取り出し、キー名を検索対象から外す
    （`raw_data::text` 全体を検索すると、`_` や `path` がすべての行のキー名に当たってしまう）。
  - `escape_like()` で `\` `%` `_` をエスケープする。
  - 取り出した値は JSON 配列のテキストになるため、値に含まれる `"` や `\` は JSON のエスケープ後の形（`\"`、`\\`）で比べることになる。

### 性能
- インデックスは使わず、全行を走査する（行ごとに JSONB 変換とパスの評価をする）。
  ほかの条件（期間・イベントタイプなど）と組み合わせると対象行が減る。
  件数が増えて遅くなったら、値を取り出した式に pg_trgm の GIN インデックスを張ることを検討する。

## Frontend

- `EventListFilters` に `event_type?: EventType` と `q?: string` を追加し、`fetchEvents` がクエリに付ける。
- `EventFilters` にイベントタイプの選択欄（`EVENT_TYPE_OPTIONS`）と検索欄（`maxLength=200`）を追加する。
  - protocol を選ぶと、そのプロトコルのイベントタイプだけを出し、矛盾する選択は外す。
  - 「適用」で前後の空白を除いた検索文字列を渡す。「クリア」で両方とも初期化する。

## テスト

- `tests/test_collector/test_event_type.py`: `EventType` の値、記録がただの文字列になること、フロントの選択肢・型との一致
- `tests/test_api/test_events_and_auth.py`: パラメータの受け渡し、不正なイベントタイプと長すぎる検索は 422、空白だけの検索は無視
- `tests/integration/test_repository_and_context.py`（実 PostgreSQL）: イベントタイプ、大文字・小文字を区別しない部分一致、
  `%` `_` が文字どおり、キー名に当たらない、入れ子と数値に当たる、ほかのフィルタとの組み合わせ
- `frontend/src/components/EventFilters.test.tsx`、`frontend/src/api/client.test.ts`
