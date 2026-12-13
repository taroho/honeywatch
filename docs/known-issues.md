# 既知の課題

spec・ドキュメントとコードを突き合わせた結果（`docs/audit-2026-12-12.md`）のうち、
**今は修正せず、課題として残すと決めたもの**をまとめる。番号は監査結果の番号。

---

## SSH Honeypot

### D2: 「10 回試行したら切断する」が実装されていない（現状のまま）
- spec 1（design.md:288、tasks.md:14）は、1 接続あたり最大 10 回の認証試行を許可し、その後切断するとしている。
- 実装は上限（`HONEYPOT_SSH_MAX_AUTH_ATTEMPTS`、既定 10）に達してもログを出して `False` を返すだけで、こちらから切断はしない（`src/honeywatch/honeypot/ssh.py:253-262`）。接続はクライアント側が諦めるか、タイムアウト（30 秒）で終わる。
- 方針: 現状の挙動のままにする。spec 1 の tasks.md には未実装である旨を注記済み。

## ポート構成

### D5: spec 1 のポート記述が古い（今の実装が正）
- spec 1（design.md:24,62-63,88-89）は SSH 2222、HTTP 8080 を公開すると書いている。
- 実装は次のとおりで、こちらが正しい。
  - ホストの 22 → コンテナの 2222
  - ホストの 80 → コンテナの 8081、ホストの 8080 → コンテナの 8080（修正 spec 2.03 以降）
  - 記録する宛先ポートを `HONEYPOT_SSH_PUBLIC_PORT` / `HONEYPOT_HTTP_PUBLIC_PORT` で指定できる（`config.py:53,66`）
- 残っている課題:
  - spec 1 の記述を実装に合わせて更新していない。これらの変更（22 番への移動、80 番の公開、`*_PUBLIC_PORT`）には対応する spec が無い。
  - ~~80 宛てと 8080 宛てを区別できない~~ → 修正 spec 2.03 で解消。コンテナ内で 8080 と 8081 の 2 つのポートで待ち受け、80 宛ては `destination_port=80`、8080 宛ては 8080 として記録する。

## 攻撃分類（spec 2）

### D11: Timeline を攻撃タイプ別・Severity 別に集計していない
- spec 2 の requirements.md:52 は、時間帯ごとの件数を攻撃タイプ別・Severity 別にも集計するとしている。tasks.md に対応するタスクは無い。
- 実装の timeline は total / ssh / http だけを返す（`db/repositories/attack.py` の `get_timeline`、`frontend/src/components/AttackTimeline.tsx`）。

### D12: port_scan の閾値が spec と違う
- spec 2 の design.md:126 は `min_distinct_ports: 5`。
- 実装は 3（`config/detection_rules.yaml:18`、`detection/patterns.py:31`）。
- 補足: 以前は宛先ポートが 22 と 8080 の 2 種類しか記録されず、どちらの値でも port_scan に当たらなかった。修正 spec 2.03 で 80 も記録されるようになり、閾値 3 で 22・80・8080 に来た IP が port_scan になる。

### D13: IPContext の Redis キー名が spec と違う
- spec 2 の design.md:205 は `honeywatch:ipctx:<ip>` の 1 キー。
- 実装は試行回数（`honeywatch:ipctx:attempts:<ip>`、Sorted Set）とポート（`honeywatch:ipctx:portsz:<ip>`、Sorted Set）の 2 キーに分かれている（`detection/ipcontext.py`）。
- ポートのキーは、port_scan の時間窓を効かせる修正（A8）で Set から Sorted Set に変え、型が衝突しないよう名前も `ports` から `portsz` に変えた。

### D14: `classify` が同期関数
- spec 2 の design.md:69 は `async def classify(...)`。
- 実装は同期関数の `def classify`（`detection/classifier.py:65`）。I/O を含まない純粋な判定なので、動作上の問題は無い。

### D15: Detection Rule の YAML が spec の例より広がっている
- spec 2 の design.md:120-144 の YAML 例に対し、実装（`config/detection_rules.yaml`）には次が追加されている。
  - credential_attack の項目一式（usernames / passwords / emails / http_enabled。HTTP 向けは spec 7 による）
  - http_scan の `protocol` と 4 つのパス
  - command_injection のパターン（`` ` ``、`wget `、`curl `、`/bin/sh`、`/bin/bash`）
  - Severity の条件（HIGH の credential_attack min_attempts 50、MEDIUM の credential_attack、LOW の brute_force）
- spec 2 の design.md は更新されていない。

### D16: 分類の優先順位・Risk レベルの閾値・頻度スコアの式が spec に無い
- 実装で決まっているが、spec 2 に定義が無いもの:
  - 分類の優先順位: command_injection > credential_attack > brute_force > port_scan > http_scan > suspicious_request（`classifier.py:93-114`）。弱いユーザー名を使った SSH 試行は brute_force ではなく credential_attack になる。
  - Risk レベル: 70 以上で HIGH、40 以上で MEDIUM（`analysis/ip.py:102-106`）
  - 頻度スコア: 200 件で上限 40 点になる線形の式（`analysis/ip.py:28,72-75`）

### D17: risk-ranking の候補の選び方と期間の扱い
- spec 2 の design.md:184-186 は、期間内の Risk Score の高い順に並べるとしている。
- 実装は次のとおり（`api/routes/analysis.py:95-98`、`db/repositories/attack.py:513-529`）。
  - 先に期間内のイベント数で上位 `max(limit*3, 30)` 件の IP に絞り、その中を Risk Score 順に並べる。件数は少ないが Risk Score の高い IP は候補から漏れうる。
  - 攻撃タイプと Severity は期間で絞らず、全期間から取っている。期間で絞っているのは total_events だけ。

### D18: backfill が時間窓を使っていない
- spec 2 の design.md:212 は、時系列順に IPContext を再構築しながら分類するとしている。
- 実装は時間窓を使わず、全期間の累積件数で近似している（`detection/backfill.py:35-50`）。Worker の分類結果とは一致しないことがある。
- また、未分類のイベントを一度に全件読み込む。`BATCH_SIZE` は commit の間隔として使っているだけ（`backfill.py:73-78,116-118`）。

## SSH 接続の記録（spec 2.01 / 2.02）

### D19: spec 2.01 の保存（Preservation）テストが無い
- spec 2.01 の tasks.md:46-62 は `tests/test_honeypot/test_ssh_preservation.py` を作るとしている（既存の分類結果が変わらないこと、HTTP に影響しないこと、attempts の排他性の parametrize）。design.md:197 は「イベントループが無いときの warning へのフォールバック」のテストも求めている。
- どれも存在しない。tasks.md のチェックも `[ ]` のまま。

### D20: spec 2.02 の中でテスト方針が矛盾している
- design.md:274-290 は parametrize で Property 1〜3 のテストを置くとしているが、tasks.md の Notes は「自動テストは作成しない」としている。
- `connection_username` を検証するテストは無い。

## GeoIP・イベント一覧（spec 3 / 4 / 4.01）

### D21: GeoIP DB 未ロード時の警告ログが最初の 1 回だけ
- spec 4 の requirements.md:57 は、DB が読み込まれていない状態で IP が来たら警告ログを 1 件出すとしている。
- 実装は、インスタンスごとに最初の 1 回だけ出す（`analysis/geoip.py:98-99,181-183`）。テストもこの挙動を前提にしている（`tests/test_analysis/test_geoip.py:222-237`）。

### D22: GeoIP を引かない IP の範囲が spec より広い
- spec 4 の requirements.md:42,54 は、private / loopback / link-local / reserved を DB を引かずに「未解決」とするとしている。
- 実装は unspecified（`0.0.0.0` など）と multicast も同じ扱いにしている（`analysis/geoip.py:198-205`）。

### D23: spec 4 のテストの一部が無い
- design.md:498,522-526 が挙げる次のテストが無い。
  - Property 3 の IPv6（RFC 4193）のケース。今のテストは IPv4 だけ。
  - `GEOIP_DATABASE_PATH` が `GeoIPSettings` に反映されること（要件 1.9）
  - geo を永続化するコードや新しいマイグレーションが無いこと（要件 6.1 / 6.2）
  - 国別集計が 3 秒以内に返ること（requirements.md:97）
  - GeoMap のマーカー表示と除外
  - country-summary の不正な ISO 日時のテストの `end` 側（`start` 側だけある。`tests/test_api/test_geo.py:302`）

### D24: spec 4.01 のタグ付きプロパティテストが無い
- spec 4.01 の design.md:327-338 は、Property 1〜5 を「Feature: 4.01-fix-geoip-map-period-filter」タグ付きの Hypothesis テストにするとしている。spec 4.01 には tasks.md が無い。
- そのタグのテストは 0 件。一部は spec 5 のテストでカバーされている（all のとき since=None、1y のとき 365 日、不正な period で 422、period 変換の一貫性）。
- リポジトリ単体で `get_top_ips` に since を渡したときの絞り込み（Property 5）と、period を省略したときの既定値（24h、limit 10）の検証は無い。
- なお、spec 4.01 の Geo_Map 専用の期間タブは、spec 5 の統一期間セレクタで置き換えられている。

### D25: spec 3 の「events API 以外は呼ばない」が spec 4 で変わった
- spec 3 の requirements.md:91 は、イベント一覧のデータ取得は `GET /api/v1/events` だけで、追加の API 呼び出しはしないとしている。
- spec 4 で「国」列が追加され、ページ内のユニークな IP ごとに `GET /geo/ips/{ip}` を呼んでいる（`frontend/src/pages/EventListPage.tsx:56-91`）。1 ページ最大 100 件なので、最大 100 回の追加リクエストになる。
- spec 3 の記述は更新されていない。
