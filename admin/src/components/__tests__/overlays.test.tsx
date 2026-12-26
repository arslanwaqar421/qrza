// @vitest-environment jsdom
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { dialogs, TOAST_MS } from "@/lib/client/dialogs";

import { Overlays } from "../overlays";

let pathname = "/";
vi.mock("next/navigation", () => ({ usePathname: () => pathname }));

afterEach(() => {
  cleanup();
  pathname = "/";
  vi.useRealTimers();
});

const REMOVE = { title: "Remove Sana?", text: "She will lose access.", action: "Remove", stop: true };

/** Asks, and gives the answer once there is one (undefined until then). */
function ask<T>(question: () => Promise<T>): { answer?: T } {
  const asked: { answer?: T } = {};
  act(() => {
    void question().then((answer) => {
      asked.answer = answer;
    });
  });
  return asked;
}

describe("Overlays", () => {
  it("asks in a dialog named by its question and answers yes", async () => {
    render(<Overlays />);
    const asked = ask(() => dialogs.confirm(REMOVE));
    const dialog = screen.getByRole("dialog", { name: "Remove Sana?" });
    expect(dialog.textContent).toContain("She will lose access.");
    await userEvent.setup().click(screen.getByRole("button", { name: "Remove" }));
    expect(asked.answer).toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("answers no on Cancel, on closing, and when the page changes under it", async () => {
    const view = render(<Overlays />);
    let asked = ask(() => dialogs.confirm(REMOVE));
    await userEvent.setup().click(screen.getByRole("button", { name: "Cancel" }));
    expect(asked.answer).toBe(false);

    // Escape closes the dialog in a browser, which then says so.
    asked = ask(() => dialogs.confirm(REMOVE));
    act(() => screen.getByRole<HTMLDialogElement>("dialog").close());
    await waitFor(() => expect(asked.answer).toBe(false));

    asked = ask(() => dialogs.confirm(REMOVE));
    pathname = "/account";
    view.rerender(<Overlays />);
    await waitFor(() => expect(asked.answer).toBe(false));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("asks one thing at a time", async () => {
    render(<Overlays />);
    const first = ask(() => dialogs.confirm(REMOVE));
    ask(() => dialogs.confirm({ title: "Leave?", action: "Leave", dismiss: "Stay" }));
    await waitFor(() => expect(first.answer).toBe(false));
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    await userEvent.setup().click(screen.getByRole("button", { name: "Stay" }));
  });

  it("asks for a few words, trimmed, and tells no words from no", async () => {
    render(<Overlays />);
    const user = userEvent.setup();
    const question = { title: "Not received?", action: "Not received", note: { label: "Why?", maxLength: 500 } };
    let asked = ask(() => dialogs.prompt(question));
    const field = screen.getByLabelText<HTMLInputElement>("Why?");
    expect(field.maxLength).toBe(500);
    await user.type(field, "  Wrong amount {Enter}");
    expect(asked.answer).toBe("Wrong amount");

    asked = ask(() => dialogs.prompt(question));
    await user.click(screen.getByRole("button", { name: "Not received" }));
    expect(asked.answer).toBe("");

    asked = ask(() => dialogs.prompt(question));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(asked.answer).toBeNull();
  });

  it("says something worked for a moment", () => {
    vi.useFakeTimers();
    render(<Overlays />);
    act(() => dialogs.toast("Expense added"));
    expect(screen.getByRole("status").textContent).toBe("Expense added");
    act(() => vi.advanceTimersByTime(TOAST_MS));
    expect(screen.getByRole("status").textContent).toBe("");
  });
});
