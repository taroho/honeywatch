import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { EventFilters } from "./EventFilters";

/** spec 8: イベントタイプの絞り込みとリクエストデータ検索 */
describe("EventFilters", () => {
  const setup = (filters = {}) => {
    const onChange = vi.fn();
    render(<EventFilters filters={filters} onChange={onChange} />);
    return onChange;
  };
  const apply = () => fireEvent.click(screen.getByRole("button", { name: "適用" }));

  it("イベントタイプと検索文字列（前後の空白を除く）を filters に入れる", () => {
    const onChange = setup();
    fireEvent.change(screen.getByLabelText("イベントタイプ"), {
      target: { value: "http_request" },
    });
    fireEvent.change(screen.getByLabelText("リクエストデータ検索"), {
      target: { value: "  wget  " },
    });
    apply();
    expect(onChange).toHaveBeenCalledWith({ event_type: "http_request", q: "wget" });
  });

  it("空白だけの検索は filters に入れない", () => {
    const onChange = setup();
    fireEvent.change(screen.getByLabelText("リクエストデータ検索"), {
      target: { value: "   " },
    });
    apply();
    expect(onChange).toHaveBeenCalledWith({});
  });

  it("protocol を選ぶと、そのプロトコルのイベントタイプだけを出す", () => {
    setup();
    fireEvent.change(screen.getByLabelText("プロトコル"), { target: { value: "ssh" } });
    const options = Array.from(
      (screen.getByLabelText("イベントタイプ") as HTMLSelectElement).options
    ).map((o) => o.value);
    expect(options).toEqual(["", "ssh_connection", "ssh_login_attempt"]);
  });

  it("protocol を変えて矛盾したイベントタイプの選択は外す", () => {
    const onChange = setup();
    fireEvent.change(screen.getByLabelText("イベントタイプ"), {
      target: { value: "http_login_attempt" },
    });
    fireEvent.change(screen.getByLabelText("プロトコル"), { target: { value: "ssh" } });
    expect((screen.getByLabelText("イベントタイプ") as HTMLSelectElement).value).toBe("");
    apply();
    expect(onChange).toHaveBeenCalledWith({ protocol: "ssh" });
  });

  it("適用中のフィルタを初期表示し、クリアで全解除する", () => {
    const onChange = setup({ event_type: "ssh_login_attempt", q: "root" });
    expect((screen.getByLabelText("イベントタイプ") as HTMLSelectElement).value).toBe(
      "ssh_login_attempt"
    );
    expect((screen.getByLabelText("リクエストデータ検索") as HTMLInputElement).value).toBe(
      "root"
    );
    fireEvent.click(screen.getByRole("button", { name: "クリア" }));
    expect(onChange).toHaveBeenCalledWith({});
    expect((screen.getByLabelText("リクエストデータ検索") as HTMLInputElement).value).toBe("");
  });
});
