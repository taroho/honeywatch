import { describe, expect, it } from "vitest";
import { formatTimelineLabel, timelineIntervalFor } from "./timeline";

describe("timelineIntervalFor", () => {
  it("短い期間ほど細かい間隔にする（1h を 1 時間間隔にすると点が 1〜2 個しかない）", () => {
    expect(timelineIntervalFor("1h")).toBe("5m");
    expect(timelineIntervalFor("6h")).toBe("15m");
    expect(timelineIntervalFor("24h")).toBe("1h");
    expect(timelineIntervalFor("7d")).toBe("1h");
    expect(timelineIntervalFor("1y")).toBe("1h");
    expect(timelineIntervalFor("all")).toBe("1h");
  });
});

describe("formatTimelineLabel", () => {
  it("月単位は日本時間の年月で表示する（UTC の前日 15:00 = 日本時間の月初）", () => {
    expect(formatTimelineLabel("2026-02-28T15:00:00+00:00", "1y")).toBe("2026/03");
    expect(formatTimelineLabel("2025-12-31T15:00:00+00:00", "all")).toBe("2026/01");
  });

  it("7d は日付つきで、同じ時刻でも日ごとに区別できる", () => {
    const a = formatTimelineLabel("2026-03-01T05:00:00Z", "7d");
    const b = formatTimelineLabel("2026-03-02T05:00:00Z", "7d");
    expect(a).toMatch(/^\d{2}\/\d{2} \d{2}:\d{2}$/);
    expect(a).not.toBe(b);
    expect(a.slice(-5)).toBe(b.slice(-5));
  });

  it("24h などは時刻だけを表示する", () => {
    expect(formatTimelineLabel("2026-03-01T05:30:00Z", "24h")).toMatch(/^\d{2}:\d{2}$/);
    expect(formatTimelineLabel("2026-03-01T05:30:00Z", "1h")).toMatch(/^\d{2}:\d{2}$/);
  });
});
