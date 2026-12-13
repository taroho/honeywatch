import { describe, expect, it } from "vitest";
import { periodToRange } from "./period";

describe("periodToRange", () => {
  const now = new Date("2026-06-15T12:00:00.000Z");

  it("all は start/end を付けない（全期間）", () => {
    expect(periodToRange("all", now)).toEqual({});
  });

  it.each([
    ["1h", "2026-06-15T11:00:00.000Z"],
    ["6h", "2026-06-15T06:00:00.000Z"],
    ["24h", "2026-06-14T12:00:00.000Z"],
    ["7d", "2026-06-08T12:00:00.000Z"],
    ["1y", "2025-06-15T12:00:00.000Z"],
  ])("%s は now から遡った範囲になる", (period, start) => {
    expect(periodToRange(period, now)).toEqual({
      start,
      end: "2026-06-15T12:00:00.000Z",
    });
  });
});
