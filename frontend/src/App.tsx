import { useEffect, useState } from "react";
import { DashboardPage } from "./pages/DashboardPage";
import { EventListPage } from "./pages/EventListPage";
import { IpDetailPage } from "./pages/IpDetailPage";
import { LoginPage } from "./pages/LoginPage";
import { AUTH_EXPIRED_EVENT, isAuthenticated } from "./api/client";
import type { View } from "./types";

function App() {
  // 起動時に localStorage の認証情報有無でログイン状態を判定
  const [authed, setAuthed] = useState<boolean>(isAuthenticated());
  // 表示中のビュー（ルーティングライブラリなしで切り替える）
  const [view, setView] = useState<View>("dashboard");
  // IP 詳細ページで表示する IP と、戻り先のビュー
  const [selectedIp, setSelectedIp] = useState<string | null>(null);
  const [previousView, setPreviousView] = useState<View>("dashboard");

  // どの画面・hook で 401 になっても、ログイン画面へ戻す
  useEffect(() => {
    const handleExpired = () => setAuthed(false);
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpired);
  }, []);

  // 未認証時はログイン画面のみを表示する（一覧・ダッシュボードは出さない）
  if (!authed) {
    return <LoginPage onLoginSuccess={() => setAuthed(true)} />;
  }

  const handleLogout = () => setAuthed(false);

  const handleSelectIp = (ip: string) => {
    setPreviousView(view === "ip" ? previousView : view);
    setSelectedIp(ip);
    setView("ip");
  };

  // 認証済み時は view に応じてページを出し分ける
  if (view === "ip" && selectedIp !== null) {
    return (
      <IpDetailPage
        key={selectedIp}
        ip={selectedIp}
        onLogout={handleLogout}
        onNavigate={setView}
        onBack={() => setView(previousView)}
        currentView={view}
      />
    );
  }

  if (view === "events") {
    return (
      <EventListPage
        onLogout={handleLogout}
        onNavigate={setView}
        currentView={view}
        onSelectIp={handleSelectIp}
      />
    );
  }

  return (
    <DashboardPage
      onLogout={handleLogout}
      onNavigate={setView}
      currentView={view}
      onSelectIp={handleSelectIp}
    />
  );
}

export default App;
