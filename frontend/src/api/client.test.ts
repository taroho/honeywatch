import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  AUTH_EXPIRED_EVENT,
  AuthError,
  fetchDashboardSummary,
  fetchEvents,
  fetchIpProfile,
  getCredentials,
  login,
  setCredentials,
} from "./client";

function mockFetch(status: number, body: unknown = {}) {
  const fn = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), { status, statusText: String(status) })
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

describe("login()", () => {
  beforeEach(() => vi.unstubAllGlobals());

  it("period なしの dashboard/summary で 200 なら成功し、認証情報を保持する", async () => {
    const fetchFn = mockFetch(200);
    await login("admin", "pw");
    expect(fetchFn).toHaveBeenCalledWith(
      "/api/v1/dashboard/summary",
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: `Basic ${btoa("admin:pw")}` }),
      })
    );
    expect(getCredentials()).not.toBeNull();
  });

  it("401 なら AuthError を投げ、認証情報を破棄する", async () => {
    mockFetch(401);
    await expect(login("admin", "wrong")).rejects.toBeInstanceOf(AuthError);
    expect(getCredentials()).toBeNull();
  });
});

describe("fetchWithAuth の 401", () => {
  beforeEach(() => vi.unstubAllGlobals());

  it("認証情報を破棄し、AUTH_EXPIRED_EVENT を通知する", async () => {
    setCredentials("admin", "pw");
    mockFetch(401);
    const listener = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, listener);

    await expect(fetchDashboardSummary("24h")).rejects.toBeInstanceOf(AuthError);

    expect(listener).toHaveBeenCalledTimes(1);
    expect(getCredentials()).toBeNull();
    window.removeEventListener(AUTH_EXPIRED_EVENT, listener);
  });
});

describe("fetchIpProfile", () => {
  beforeEach(() => vi.unstubAllGlobals());

  it("404 のときは null を返す", async () => {
    setCredentials("admin", "pw");
    mockFetch(404);
    await expect(fetchIpProfile("192.0.2.1")).resolves.toBeNull();
  });

  it("IP を URL エンコードして /analysis/ips/{ip} を呼ぶ", async () => {
    setCredentials("admin", "pw");
    const fetchFn = mockFetch(200, { source_ip: "2001:db8::1" });
    await fetchIpProfile("2001:db8::1");
    expect(fetchFn.mock.calls[0][0]).toBe("/api/v1/analysis/ips/2001%3Adb8%3A%3A1");
  });
});

describe("fetchEvents()", () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    setCredentials("admin", "pw");
  });

  it("イベントタイプと検索文字列をクエリに付ける（spec 8）", async () => {
    const fetchFn = mockFetch(200, { events: [], pagination: {} });
    await fetchEvents(1, 50, { event_type: "http_request", q: "wget http://x/a.sh&y=1" });
    const url = new URL(fetchFn.mock.calls[0][0] as string, "http://localhost");
    expect(url.searchParams.get("event_type")).toBe("http_request");
    expect(url.searchParams.get("q")).toBe("wget http://x/a.sh&y=1");
  });

  it("未指定なら付けない", async () => {
    const fetchFn = mockFetch(200, { events: [], pagination: {} });
    await fetchEvents(1, 50, {});
    const url = new URL(fetchFn.mock.calls[0][0] as string, "http://localhost");
    expect(url.searchParams.has("event_type")).toBe(false);
    expect(url.searchParams.has("q")).toBe(false);
  });
});
