# Requirements Document: Attack Timeline の表示不具合の修正

## Introduction

Dashboard の Attack Timeline（`GET /api/v1/dashboard/timeline` と `AttackTimeline` コンポーネント）を点検した結果
（2026-12-12）、次の 5 件の問題が見つかった。本 spec はこれらを修正する。

- T1: period=`1h` で interval が常に `1h` のため点が 1〜2 個しかなく、1 個だと線が描けずグラフが空に見える
- T2: 攻撃が無かった区間が返されず、0 件として表示されない（前後の点が直接つながる）
- T3: 月単位バケット（`1y` / `all`）を UTC で区切っており、日本時間の毎月 1 日 00:00〜08:59 の攻撃が前月に数えられる
- T4: 期間を切り替えた直後、古い期間のデータが新しい期間の形式で表示される
- T5: `7d` の横軸ラベルが時刻だけで、同じ時刻が 7 回並びどの日か判別できない

T5 は spec 5.01 Requirement 4.2（月単位以外は時刻のみ）の変更を含む。

## Requirements

### Requirement 1: 期間に応じた集計間隔（T1）

1. WHEN Dashboard が period=`1h` の Timeline を要求する, THE Dashboard SHALL interval=`5m` を指定する。
2. WHEN Dashboard が period=`6h` の Timeline を要求する, THE Dashboard SHALL interval=`15m` を指定する。
3. WHEN Dashboard が period=`24h` / `7d` / `1y` / `all` の Timeline を要求する, THE Dashboard SHALL interval=`1h` を指定する（`1y` / `all` はバックエンドが月単位で集計する。spec 5.01）。

### Requirement 2: 0 件区間の補完（T2）

1. THE Timeline_Endpoint SHALL 集計範囲の全区間（since を含む区間から until を含む区間まで）を時刻順に返し、攻撃が無い区間は `total` / `ssh` / `http` を 0 とする。
2. WHEN since が無い（period=`all`）, THE Timeline_Endpoint SHALL 最も古い攻撃の区間から until を含む区間までを返す。攻撃が 0 件なら空の配列を返す。
3. IF 区間数が上限（10,000）を超える, THEN THE Timeline_Endpoint SHALL 補完せずに攻撃があった区間だけを返す。
4. THE Timeline_Endpoint SHALL レスポンス構造（`timeline` 配列と `timestamp` / `total` / `ssh` / `http`）を変更しない。

### Requirement 3: 月の区切りを日本時間にする（T3）

1. THE Timeline_Endpoint SHALL 月単位バケットを日本時間（`Asia/Tokyo`）の月初 00:00 で区切る。
2. THE Timeline SHALL 月単位のラベル（`YYYY/MM`）を日本時間の年月で表示する。

### Requirement 4: 期間切り替え時の表示（T4）

1. WHEN 利用者が期間を切り替える, THE Timeline SHALL 新しい期間のデータが届くまで読み込み中を表示し、古い期間のデータを表示しない。

### Requirement 5: 7d の横軸ラベル（T5）

1. WHEN period=`7d`, THE Timeline SHALL 横軸ラベルを日付つき（`MM/DD HH:mm`）で表示する。
2. WHEN period=`1h` / `6h` / `24h`, THE Timeline SHALL 横軸ラベルを従来どおり時刻（`HH:mm`）で表示する。
