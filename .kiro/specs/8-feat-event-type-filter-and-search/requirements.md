# Requirements Document: イベント一覧のイベントタイプ絞り込みとリクエストデータ検索

## Introduction

イベント一覧ページ（spec 3）で絞り込めるのは protocol・送信元 IP・期間だけで、
「SSH のログイン試行だけを見たい」「`wget` を含むリクエストを探したい」といった分析ができなかった。
イベントタイプでの絞り込みと、リクエストデータ（`raw_data`）の検索を追加する。

## Requirements

### Requirement 1: イベントタイプでの絞り込み

1. THE Events_API SHALL `GET /api/v1/events` に `event_type` パラメータを受け付け、指定されたイベントタイプのイベントだけを返す。
2. THE Events_API SHALL `event_type` に `ssh_connection` / `ssh_login_attempt` / `http_request` / `http_login_attempt` 以外が指定されたら 422 を返す。
3. THE Event_List_Page SHALL イベントタイプの選択欄を表示する（未選択は「すべて」）。
4. WHEN protocol が選択されている, THE Event_List_Page SHALL そのプロトコルのイベントタイプだけを選択肢に出し、矛盾する選択は外す。

### Requirement 2: リクエストデータの検索

1. THE Events_API SHALL `GET /api/v1/events` に `q` パラメータを受け付け、`raw_data` の値に `q` を含むイベントだけを返す。
2. THE Events_API SHALL 検索を、大文字・小文字を区別しない部分一致とする。
3. THE Events_API SHALL 検索対象を `raw_data` の値（入れ子の `headers` を含む、すべての文字列と数値）とし、キー名（`path` や `body_preview` など）には当てない。
4. THE Events_API SHALL `q` の `%` と `_` を、ワイルドカードではなく文字どおりに扱う。
5. THE Events_API SHALL `q` の前後の空白を除き、空なら絞り込まない。200 文字を超えたら 422 を返す。
6. THE Event_List_Page SHALL リクエストデータの検索欄を表示する。

### Requirement 3: 既存の挙動

1. THE Events_API SHALL 新しいパラメータが無いときの結果を変えない。
2. THE Event_List_Page SHALL 既存のフィルタ（protocol・送信元 IP・期間）と組み合わせて使えるようにし、「適用」で 1 ページ目に戻り、「クリア」で全フィルタを解除する（spec 3 Requirement 3 と同じ）。

## 対象外

- 検索結果の強調表示
- 検索用のインデックス（件数が増えて遅くなったら pg_trgm などを検討する）
