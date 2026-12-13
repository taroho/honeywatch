import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { CountryRankingTable, MAX_COUNTRIES } from "./CountryRankingTable";
import { MAX_TOP_IPS, TopIPsTable } from "./TopIPsTable";

const ips = Array.from({ length: 20 }, (_, i) => ({
  source_ip: `192.0.2.${i + 1}`,
  event_count: 100 - i,
}));

describe("TopIPsTable（spec 5.02）", () => {
  it("20 件渡されても上位 10 件だけ表示する", () => {
    render(<TopIPsTable data={ips} loading={false} />);
    expect(MAX_TOP_IPS).toBe(10);
    expect(screen.getByText("192.0.2.10")).toBeInTheDocument();
    expect(screen.queryByText("192.0.2.11")).not.toBeInTheDocument();
  });

  it("空なら No data available", () => {
    render(<TopIPsTable data={[]} loading={false} />);
    expect(screen.getByText("No data available")).toBeInTheDocument();
  });

  it("onSelectIp を渡すと IP クリックで呼ばれる", async () => {
    const onSelectIp = vi.fn();
    render(<TopIPsTable data={ips} loading={false} onSelectIp={onSelectIp} />);
    await userEvent.click(screen.getByRole("button", { name: "IP 詳細を表示: 192.0.2.3" }));
    expect(onSelectIp).toHaveBeenCalledWith("192.0.2.3");
  });
});

describe("CountryRankingTable（spec 5.02）", () => {
  it("上位 10 か国だけ表示し、UNKNOWN は「不明」", () => {
    const data = [
      { country_code: "UNKNOWN", count: 50 },
      ...Array.from({ length: 15 }, (_, i) => ({
        country_code: `C${String(i).padStart(2, "0")}`,
        count: 40 - i,
      })),
    ];
    render(<CountryRankingTable data={data} loading={false} />);
    expect(MAX_COUNTRIES).toBe(10);
    expect(screen.getByText("不明")).toBeInTheDocument();
    expect(screen.getByText("C08")).toBeInTheDocument();
    expect(screen.queryByText("C09")).not.toBeInTheDocument();
  });
});
