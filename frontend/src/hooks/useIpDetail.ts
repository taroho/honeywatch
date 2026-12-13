import { useEffect, useState } from "react";
import { fetchEvents, fetchIpGeo, fetchIpProfile } from "../api/client";
import type { AttackEvent, GeoLocation, IpProfile, Pagination } from "../types";

/** IP 詳細ページで 1 ページに表示するイベント件数 */
export const IP_EVENTS_PER_PAGE = 20;

/**
 * IP 詳細ページ用のデータ取得フック（spec 2 Task 10）
 *
 * - プロファイル（GET /analysis/ips/{ip}）。該当なしなら notFound=true
 * - 地理情報（GET /geo/ips/{ip}）。失敗しても画面は出す（geo=null）
 * - その IP のイベント履歴（GET /events?source_ip=...）。page でページ送り
 */
export function useIpDetail(ip: string, page: number) {
  const [profile, setProfile] = useState<IpProfile | null>(null);
  const [geo, setGeo] = useState<GeoLocation | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [events, setEvents] = useState<AttackEvent[]>([]);
  const [pagination, setPagination] = useState<Pagination | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // プロファイルと地理情報（IP が変わったときだけ取得）
  useEffect(() => {
    let mounted = true;
    setLoading(true);
    setNotFound(false);
    setError(null);

    const load = async () => {
      try {
        const [p, g] = await Promise.all([
          fetchIpProfile(ip),
          fetchIpGeo(ip).catch(() => null),
        ]);
        if (!mounted) return;
        setProfile(p);
        setNotFound(p === null);
        setGeo(g?.geo ?? null);
      } catch (e) {
        if (mounted) setError(e instanceof Error ? e.message : "Unknown error");
      } finally {
        if (mounted) setLoading(false);
      }
    };
    load();

    return () => {
      mounted = false;
    };
  }, [ip]);

  // イベント履歴（IP またはページが変わったときに取得）
  useEffect(() => {
    let mounted = true;
    const load = async () => {
      try {
        const res = await fetchEvents(page, IP_EVENTS_PER_PAGE, { source_ip: ip });
        if (!mounted) return;
        setEvents(res.events);
        setPagination(res.pagination);
      } catch (e) {
        if (mounted) setError(e instanceof Error ? e.message : "Unknown error");
      }
    };
    load();
    return () => {
      mounted = false;
    };
  }, [ip, page]);

  return { profile, geo, notFound, events, pagination, loading, error };
}
