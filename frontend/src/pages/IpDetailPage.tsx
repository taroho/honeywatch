import { useState } from "react";
import { Header } from "../components/Header";
import { EventTable } from "../components/EventTable";
import { EventDetailModal } from "../components/EventDetailModal";
import { Pagination } from "../components/Pagination";
import { useIpDetail } from "../hooks/useIpDetail";
import { clearCredentials } from "../api/client";
import { formatCountry } from "../utils/format";
import type { AttackEvent, View } from "../types";

/**
 * IP 詳細ページ（spec 2 Task 10）
 *
 * 1 つの送信元 IP について、Risk Score・攻撃タイプ・観測期間・地理情報と、
 * その IP のイベント履歴（ページ送り・詳細モーダル付き）を表示する。
 */
interface IpDetailPageProps {
  /** 表示対象の送信元 IP */
  ip: string;
  /** ログアウト時に呼ばれるコールバック */
  onLogout: () => void;
  /** ビュー切替時に呼ばれるコールバック */
  onNavigate: (view: View) => void;
  /** 「戻る」押下時に呼ばれるコールバック */
  onBack: () => void;
  /** 現在表示中のビュー（ヘッダーのアクティブ表示に利用） */
  currentView: View;
}

// Risk レベルごとの色クラス（RiskRankingTable と同じ）
const RISK_LEVEL_STYLE: Record<string, string> = {
  HIGH: "bg-red-900/30 text-hw-danger",
  MEDIUM: "bg-amber-900/30 text-hw-ssh",
  LOW: "bg-emerald-900/30 text-hw-http",
};

function formatDateTime(value: string | null): string {
  return value ? new Date(value).toLocaleString("ja-JP") : "-";
}

export function IpDetailPage({
  ip,
  onLogout,
  onNavigate,
  onBack,
  currentView,
}: IpDetailPageProps) {
  const [page, setPage] = useState(1);
  const [selectedEvent, setSelectedEvent] = useState<AttackEvent | null>(null);
  const { profile, geo, notFound, events, pagination, loading, error } = useIpDetail(
    ip,
    page
  );

  const handleLogout = () => {
    clearCredentials();
    onLogout();
  };

  return (
    <div className="min-h-screen bg-hw-bg p-6">
      <div className="max-w-7xl mx-auto">
        <div className="flex items-start justify-between">
          <div className="flex-1">
            <Header currentView={currentView} onNavigate={onNavigate} />
          </div>
          <button
            onClick={handleLogout}
            className="ml-4 px-3 py-1 rounded text-xs font-medium bg-hw-card text-gray-400 hover:text-gray-200 border border-hw-border"
          >
            ログアウト
          </button>
        </div>

        <div className="flex items-center gap-3 mb-4">
          <button
            type="button"
            onClick={onBack}
            className="px-3 py-1 rounded text-xs font-medium bg-hw-card text-gray-400 hover:text-gray-200 border border-hw-border"
          >
            ← 戻る
          </button>
          <h2 className="text-lg font-bold text-gray-100">
            IP 詳細: <span className="font-mono">{ip}</span>
          </h2>
        </div>

        {error !== null && (
          <div
            role="alert"
            className="bg-red-900/30 border border-red-800 text-red-300 rounded-lg px-4 py-3 mb-4 text-sm"
          >
            データの取得に失敗しました: {error}
          </div>
        )}

        {loading ? (
          <div className="bg-hw-card border border-hw-border rounded-lg p-4 mb-6">
            <p className="text-gray-400">Loading...</p>
          </div>
        ) : notFound ? (
          <div className="bg-hw-card border border-hw-border rounded-lg p-4 mb-6">
            <p className="text-gray-400">この IP のイベントは記録されていません</p>
          </div>
        ) : (
          profile && (
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 mb-6">
              <div className="bg-hw-card border border-hw-border rounded-lg p-4">
                <h3 className="text-sm font-medium text-gray-300 mb-2">Risk Score</h3>
                <div className="flex items-center gap-3">
                  <span className="text-3xl font-bold text-gray-100">
                    {profile.risk_score}
                  </span>
                  <span
                    className={`px-2 py-0.5 rounded text-xs font-medium ${
                      RISK_LEVEL_STYLE[profile.risk_level] ?? ""
                    }`}
                  >
                    {profile.risk_level}
                  </span>
                </div>
                <p className="text-xs text-gray-500 mt-2">
                  総イベント数: {profile.total_events.toLocaleString()}
                </p>
              </div>

              <div className="bg-hw-card border border-hw-border rounded-lg p-4">
                <h3 className="text-sm font-medium text-gray-300 mb-2">観測期間・所在地</h3>
                <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                  <dt className="text-gray-400">初回</dt>
                  <dd className="text-gray-200">{formatDateTime(profile.first_seen)}</dd>
                  <dt className="text-gray-400">最終</dt>
                  <dd className="text-gray-200">{formatDateTime(profile.last_seen)}</dd>
                  <dt className="text-gray-400">国</dt>
                  <dd className="text-gray-200">{formatCountry(geo)}</dd>
                  <dt className="text-gray-400">都市</dt>
                  <dd className="text-gray-200">{geo?.city ?? "-"}</dd>
                </dl>
              </div>

              <div className="bg-hw-card border border-hw-border rounded-lg p-4">
                <h3 className="text-sm font-medium text-gray-300 mb-2">攻撃タイプ</h3>
                {profile.attack_types.length === 0 ? (
                  <p className="text-gray-500 text-sm">分類なし</p>
                ) : (
                  <ul className="flex flex-wrap gap-2">
                    {profile.attack_types.map((t) => (
                      <li
                        key={t}
                        className="px-2 py-0.5 rounded text-xs font-medium bg-slate-800 text-gray-200"
                      >
                        {t}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )
        )}

        <h3 className="text-sm font-medium text-gray-300 mb-2">イベント履歴</h3>
        <EventTable data={events} loading={false} onSelect={setSelectedEvent} />
        <Pagination pagination={pagination} onPageChange={setPage} />

        <EventDetailModal event={selectedEvent} onClose={() => setSelectedEvent(null)} />
      </div>
    </div>
  );
}
