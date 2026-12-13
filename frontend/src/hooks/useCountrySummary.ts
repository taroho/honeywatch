import { useEffect, useState } from "react";
import { fetchCountrySummary } from "../api/client";
import type { CountryCount } from "../types";
import { periodToRange } from "../utils/period";

/**
 * 国別攻撃件数ランキングを取得するカスタムフック
 *
 * period（1h / 6h / 24h / 7d / 1y / all）を受け取り、取得のたびにその時点の
 * (start, end) に変換して問い合わせる。既存 hook 方針に合わせ 30秒間隔で
 * 自動ポーリングする（useTopIPs と同様）。
 *
 * 以前は呼び出し側が描画ごとに new Date() から start/end を作って渡していたため、
 * 依存配列の値が毎回変わり、取得 → 再描画 → 再取得が止まらなかった。
 * 依存を period だけにし、範囲の計算は取得時に行う。
 */
export function useCountrySummary(period: string) {
  const [data, setData] = useState<CountryCount[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;

    const load = async () => {
      try {
        const { start, end } = periodToRange(period);
        const result = await fetchCountrySummary(start, end);
        if (mounted) {
          setData(result.countries);
          setError(null);
        }
      } catch (e) {
        if (mounted) setError(e instanceof Error ? e.message : "Unknown error");
      } finally {
        if (mounted) setLoading(false);
      }
    };

    load();
    const interval = setInterval(load, 30000);

    return () => {
      mounted = false;
      clearInterval(interval);
    };
  }, [period]);

  return { data, loading, error };
}
