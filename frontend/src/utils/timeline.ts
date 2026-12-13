/**
 * Attack Timeline の表示用ヘルパー（修正 spec 5.03）.
 */

/** 月単位バケット（1y / all）の区切りに使うタイムゾーン。バックエンドの TIMELINE_MONTH_TZ と揃える */
const MONTH_TIME_ZONE = "Asia/Tokyo";

/**
 * period に応じたタイムラインの集計間隔を返す（T1）.
 *
 * 1h を 1 時間間隔で集計すると点が 1〜2 個しかなく、点が 1 個だと線が描けず
 * グラフが空に見えるため、短い期間ほど細かく区切る。
 * 1y / all はバックエンドが interval によらず月単位で集計する。
 */
export function timelineIntervalFor(period: string): "5m" | "15m" | "1h" {
  if (period === "1h") return "5m";
  if (period === "6h") return "15m";
  return "1h";
}

/**
 * タイムラインの横軸・ツールチップに表示するラベルを返す.
 *
 * - 1y / all（月単位）: `YYYY/MM`（日本時間の月。バックエンドの月の区切りと同じ）
 * - 7d: `MM/DD HH:mm`（7 日分の同じ時刻を区別できるよう日付を付ける。T5）
 * - それ以外: `HH:mm`
 */
export function formatTimelineLabel(timestamp: string, period: string): string {
  const d = new Date(timestamp);
  if (period === "1y" || period === "all") {
    const parts = new Intl.DateTimeFormat("ja-JP", {
      timeZone: MONTH_TIME_ZONE,
      year: "numeric",
      month: "2-digit",
    }).formatToParts(d);
    const year = parts.find((p) => p.type === "year")?.value ?? "";
    const month = parts.find((p) => p.type === "month")?.value ?? "";
    return `${year}/${month}`;
  }
  const time = d.toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit" });
  if (period === "7d") {
    const month = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${month}/${day} ${time}`;
  }
  return time;
}
