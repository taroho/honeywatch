/**
 * Dashboard の統一期間（period）を Country_Summary 用の (start, end) ISO8601 範囲に変換する.
 *
 * バックエンドの resolve_period_range と同一の期間定義に揃える。
 * - "all": {}（start/end 未指定＝下限なしの全期間）
 * - それ以外: end = now、start = now - 当該期間
 *
 * now を引数で受け取れるようにしてテストしやすくしている。
 */
export function periodToRange(
  period: string,
  now: Date = new Date()
): { start?: string; end?: string } {
  if (period === "all") return {}; // 下限なし＝全期間（start/end 未指定）
  const ms: Record<string, number> = {
    "1h": 3600e3,
    "6h": 6 * 3600e3,
    "24h": 24 * 3600e3,
    "7d": 7 * 24 * 3600e3,
    "1y": 365 * 24 * 3600e3,
  };
  return {
    start: new Date(now.getTime() - ms[period]).toISOString(),
    end: now.toISOString(),
  };
}
