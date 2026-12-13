import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { useTimeline } from "./useTimeline";

const point = (timestamp: string) => ({ timestamp, total: 1, ssh: 1, http: 0 });

describe("useTimeline", () => {
  it("period に応じた interval で取得する", async () => {
    const spy = vi.spyOn(client, "fetchTimeline").mockResolvedValue({ timeline: [] });

    const { rerender } = renderHook(({ period }) => useTimeline(period), {
      initialProps: { period: "1h" },
    });
    await waitFor(() => expect(spy).toHaveBeenCalledWith("1h", "5m"));

    rerender({ period: "6h" });
    await waitFor(() => expect(spy).toHaveBeenCalledWith("6h", "15m"));

    rerender({ period: "7d" });
    await waitFor(() => expect(spy).toHaveBeenCalledWith("7d", "1h"));
  });

  it("period を切り替えたら、新しいデータが届くまで読み込み中にして古いデータを出さない", async () => {
    let resolveSecond: (v: { timeline: ReturnType<typeof point>[] }) => void = () => {};
    vi.spyOn(client, "fetchTimeline")
      .mockResolvedValueOnce({ timeline: [point("2026-03-01T05:00:00Z")] })
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          })
      );

    const { result, rerender } = renderHook(({ period }) => useTimeline(period), {
      initialProps: { period: "24h" },
    });
    await waitFor(() => expect(result.current.data).toHaveLength(1));
    expect(result.current.loading).toBe(false);

    rerender({ period: "1y" });
    await waitFor(() => expect(result.current.loading).toBe(true));
    expect(result.current.data).toEqual([]);

    resolveSecond({ timeline: [point("2025-12-31T15:00:00Z"), point("2026-01-31T15:00:00Z")] });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.data).toHaveLength(2);
  });
});
