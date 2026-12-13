import { useEffect, useState } from "react";
import { fetchTimeline } from "../api/client";
import type { TimelinePoint } from "../types";
import { timelineIntervalFor } from "../utils/timeline";

/**
 * タイムラインデータを取得するカスタムフック
 * 30秒間隔で自動ポーリングする
 *
 * interval を省略すると period に応じた間隔（1h → 5m、6h → 15m、それ以外 → 1h）を使う。
 */
export function useTimeline(period: string = "24h", interval?: string) {
  const resolvedInterval = interval ?? timelineIntervalFor(period);
  const [data, setData] = useState<TimelinePoint[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;
    // 期間を切り替えたら、新しいデータが届くまで読み込み中にする（修正 spec 5.03 / T4）。
    // 古い期間のデータを新しい期間の形式で表示しないよう、データも空にする。
    setLoading(true);
    setData([]);

    const load = async () => {
      try {
        const result = await fetchTimeline(period, resolvedInterval);
        if (mounted) {
          setData(result.timeline);
          setError(null);
        }
      } catch (e) {
        if (mounted) setError(e instanceof Error ? e.message : "Unknown error");
      } finally {
        if (mounted) setLoading(false);
      }
    };

    load();
    const pollInterval = setInterval(load, 30000);

    return () => {
      mounted = false;
      clearInterval(pollInterval);
    };
  }, [period, resolvedInterval]);

  return { data, loading, error };
}
