import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import * as client from "./api/client";

const emptyPage = { events: [], pagination: { page: 1, per_page: 50, total: 0, total_pages: 0 } };

function stubDashboardApis() {
  vi.spyOn(client, "fetchDashboardSummary").mockResolvedValue({
    attacks_today: 0,
    unique_ips_today: 0,
    ssh_attempts_today: 0,
    http_attacks_today: 0,
    period_start: null,
    period_end: "2026-01-01T00:00:00Z",
  });
  vi.spyOn(client, "fetchTimeline").mockResolvedValue({ timeline: [] });
  vi.spyOn(client, "fetchGeoTopIPs").mockResolvedValue({
    ips: [
      {
        source_ip: "198.51.100.7",
        event_count: 5,
        first_seen: null,
        last_seen: null,
        geo: {
          country_code: null,
          country_name: null,
          region: null,
          city: null,
          latitude: null,
          longitude: null,
        },
      },
    ],
  });
  vi.spyOn(client, "fetchAttackTypes").mockResolvedValue({ attack_types: [] });
  vi.spyOn(client, "fetchSeveritySummary").mockResolvedValue({
    severity_summary: { HIGH: 0, MEDIUM: 0, LOW: 0 },
  });
  vi.spyOn(client, "fetchRiskRanking").mockResolvedValue({ ranking: [] });
  vi.spyOn(client, "fetchCountrySummary").mockResolvedValue({ countries: [] });
  vi.spyOn(client, "fetchEvents").mockResolvedValue(emptyPage);
}

describe("App", () => {
  beforeEach(() => {
    stubDashboardApis();
  });

  it("未ログインならログイン画面を出す", () => {
    render(<App />);
    expect(screen.getByRole("button", { name: /ログイン/ })).toBeInTheDocument();
  });

  it("どこかで 401 になったら（AUTH_EXPIRED_EVENT）ログイン画面に戻る", async () => {
    client.setCredentials("admin", "pw");
    render(<App />);
    expect(await screen.findByText("Top Source IPs")).toBeInTheDocument();

    act(() => {
      client.clearCredentials();
      window.dispatchEvent(new Event(client.AUTH_EXPIRED_EVENT));
    });

    expect(await screen.findByRole("button", { name: /ログイン/ })).toBeInTheDocument();
  });

  it("Top IPs の IP をクリックすると IP 詳細ページを開き、戻るでダッシュボードに戻る", async () => {
    client.setCredentials("admin", "pw");
    vi.spyOn(client, "fetchIpProfile").mockResolvedValue({
      source_ip: "198.51.100.7",
      first_seen: "2026-01-01T00:00:00Z",
      last_seen: "2026-01-02T00:00:00Z",
      total_events: 5,
      attack_types: ["brute_force"],
      risk_score: 42,
      risk_level: "MEDIUM",
    });
    vi.spyOn(client, "fetchIpGeo").mockResolvedValue({
      source_ip: "198.51.100.7",
      geo: {
        country_code: "JP",
        country_name: "Japan",
        region: null,
        city: "Tokyo",
        latitude: null,
        longitude: null,
      },
    });
    render(<App />);

    await userEvent.click(
      await screen.findByRole("button", { name: "IP 詳細を表示: 198.51.100.7" })
    );

    expect(await screen.findByText("42")).toBeInTheDocument();
    expect(screen.getByText("brute_force")).toBeInTheDocument();
    expect(screen.getByText("Japan (JP)")).toBeInTheDocument();
    await waitFor(() =>
      expect(client.fetchEvents).toHaveBeenCalledWith(1, 20, { source_ip: "198.51.100.7" })
    );

    await userEvent.click(screen.getByRole("button", { name: "← 戻る" }));
    expect(await screen.findByText("Top Source IPs")).toBeInTheDocument();
  });

  it("IP 詳細で該当イベントが無ければその旨を表示する", async () => {
    client.setCredentials("admin", "pw");
    vi.spyOn(client, "fetchIpProfile").mockResolvedValue(null);
    vi.spyOn(client, "fetchIpGeo").mockRejectedValue(new Error("geo down"));
    render(<App />);

    await userEvent.click(
      await screen.findByRole("button", { name: "IP 詳細を表示: 198.51.100.7" })
    );

    expect(
      await screen.findByText("この IP のイベントは記録されていません")
    ).toBeInTheDocument();
  });
});
