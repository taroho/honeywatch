import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { useCountrySummary } from "./useCountrySummary";

describe("useCountrySummary", () => {
  it("再描画しても再取得しない（以前は描画のたびに再取得が続いていた）", async () => {
    const spy = vi
      .spyOn(client, "fetchCountrySummary")
      .mockResolvedValue({ countries: [{ country_code: "JP", count: 3 }] });

    const { result, rerender } = renderHook(({ period }) => useCountrySummary(period), {
      initialProps: { period: "24h" },
    });
    await waitFor(() => expect(result.current.data).toHaveLength(1));

    rerender({ period: "24h" });
    rerender({ period: "24h" });
    await new Promise((r) => setTimeout(r, 20));

    expect(spy).toHaveBeenCalledTimes(1);
  });

  it("period が変わったら取り直し、all では start/end を付けない", async () => {
    const spy = vi
      .spyOn(client, "fetchCountrySummary")
      .mockResolvedValue({ countries: [] });

    const { rerender } = renderHook(({ period }) => useCountrySummary(period), {
      initialProps: { period: "24h" },
    });
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
    const [start, end] = spy.mock.calls[0];
    expect(start).toBeTypeOf("string");
    expect(end).toBeTypeOf("string");

    rerender({ period: "all" });
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
    expect(spy.mock.calls[1]).toEqual([undefined, undefined]);
  });
});
