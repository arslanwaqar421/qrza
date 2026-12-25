// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { dialogs } from "@/lib/client/dialogs";
import type { Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import WorkspaceSettingsPage from "../page";

afterEach(cleanup);

function renderWith(ws: Workspace, reload = vi.fn()) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload }}>
      <WorkspaceSettingsPage />
    </WorkspaceContext.Provider>,
  );
  return reload;
}

describe("oversight switch", () => {
  it("lets the Owner turn oversight on after confirming, and explains it", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      [`PATCH /api/bff/workspaces/${WORKSPACE_ID}/settings`]: () => Response.json(workspace({ oversight_enabled: true })),
    });
    const reload = renderWith(workspace({ role: "owner" }));
    expect(screen.getByRole("heading", { name: "Oversight is off" })).toBeTruthy();
    expect(screen.getByText(/recorded in the audit log/)).toBeTruthy();
    await userEvent.setup().click(screen.getByRole("button", { name: "Turn oversight on" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls[0].body).toEqual({ oversight_enabled: true });
    confirm.mockRestore();
  });

  it("does nothing when the Owner cancels", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    const calls = stubFetch({});
    renderWith(workspace({ role: "owner" }));
    await userEvent.setup().click(screen.getByRole("button", { name: "Turn oversight on" }));
    expect(calls).toHaveLength(0);
    confirm.mockRestore();
  });

  it("turns it off without asking", async () => {
    const calls = stubFetch({
      [`PATCH /api/bff/workspaces/${WORKSPACE_ID}/settings`]: () => Response.json(workspace({ oversight_enabled: false })),
    });
    const reload = renderWith(workspace({ role: "owner", oversight_enabled: true }));
    await userEvent.setup().click(screen.getByRole("button", { name: "Turn oversight off" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls[0].body).toEqual({ oversight_enabled: false });
  });

  it("shows an Admin the state but no switch", () => {
    renderWith(workspace({ role: "admin", oversight_enabled: true }));
    expect(screen.queryByRole("button", { name: /Turn oversight/ })).toBeNull();
    expect(screen.getByText(/Oversight is on/)).toBeTruthy();
  });

  it("offers no switch in a personal or archived workspace", () => {
    renderWith(workspace({ role: "owner", type: "personal" }));
    expect(screen.queryByRole("button", { name: /Turn oversight/ })).toBeNull();
    cleanup();
    renderWith(workspace({ role: "owner", status: "archived" }));
    expect(screen.queryByRole("button", { name: /Turn oversight/ })).toBeNull();
  });
});

describe("workspace settings", () => {
  it("sends only the fields that changed", async () => {
    const calls = stubFetch({
      [`PATCH /api/bff/workspaces/${WORKSPACE_ID}`]: () => Response.json(workspace({ name: "Flat 5" })),
    });
    const reload = renderWith(workspace({ role: "admin" }));
    const user = userEvent.setup();
    const form = screen.getByRole("form", { name: "Workspace details" });
    const name = within(form).getByLabelText("Name");
    await user.clear(name);
    await user.type(name, "Flat 5");
    await user.click(within(form).getByRole("button", { name: "Save details" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls[0].body).toEqual({ name: "Flat 5" });
    expect(screen.queryByText(/Archive this workspace/)).toBeNull();
  });

  it("saves the currency and settlement policy through the settings endpoint", async () => {
    const calls = stubFetch({
      [`PATCH /api/bff/workspaces/${WORKSPACE_ID}/settings`]: () =>
        Response.json(workspace({ base_currency: "USD", settlement_policy: "recipient_confirmation" })),
    });
    const reload = renderWith(workspace({ role: "admin" }));
    const user = userEvent.setup();
    const form = screen.getByRole("form", { name: "Workspace settings" });
    await user.selectOptions(within(form).getByLabelText("Base currency"), "USD");
    await user.selectOptions(within(form).getByLabelText("Settlements"), "recipient_confirmation");
    await user.click(within(form).getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls).toHaveLength(1);
    expect(calls[0].body).toEqual({ base_currency: "USD", settlement_policy: "recipient_confirmation" });
    expect(screen.getByText(/pending ones keep the policy/)).toBeTruthy();
  });

  it("locks the base currency once the workspace has an expense", async () => {
    const calls = stubFetch({
      [`PATCH /api/bff/workspaces/${WORKSPACE_ID}/settings`]: () =>
        Response.json(workspace({ currency_locked: true, settlement_policy: "recipient_confirmation" })),
    });
    renderWith(workspace({ role: "owner", currency_locked: true }));
    const user = userEvent.setup();
    const form = screen.getByRole("form", { name: "Workspace settings" });
    const currency = within(form).getByLabelText("Base currency") as HTMLSelectElement;
    expect(currency.disabled).toBe(true);
    expect(currency.getAttribute("aria-describedby")).toBe("currency-locked");
    expect(document.getElementById("currency-locked")?.textContent).toMatch(/base currency is locked/);
    await user.selectOptions(within(form).getByLabelText("Settlements"), "recipient_confirmation");
    await user.click(within(form).getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ settlement_policy: "recipient_confirmation" });
  });

  it("sends nothing when nothing changed", async () => {
    const calls = stubFetch({});
    renderWith(workspace({ role: "admin" }));
    const user = userEvent.setup();
    await user.click(
      within(screen.getByRole("form", { name: "Workspace settings" })).getByRole("button", { name: "Save settings" }),
    );
    await user.click(
      within(screen.getByRole("form", { name: "Workspace details" })).getByRole("button", { name: "Save details" }),
    );
    expect(calls).toHaveLength(0);
  });

  it("shows a read-only view to a member", () => {
    renderWith(workspace({ role: "member", description: "Shared flat", currency_locked: true }));
    expect(screen.queryByRole("form", { name: "Workspace settings" })).toBeNull();
    expect(screen.queryByRole("form", { name: "Workspace details" })).toBeNull();
    expect(screen.getByText("Shared flat")).toBeTruthy();
    expect(screen.getByText("(locked)")).toBeTruthy();
  });

  it("asks before an owner archives", async () => {
    const calls = stubFetch({
      [`POST /api/bff/workspaces/${WORKSPACE_ID}/archive`]: () => Response.json(workspace({ status: "archived" })),
    });
    const reload = renderWith(workspace());
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Archive workspace…" }));
    expect(calls).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Archive Flat 4" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls[0].key).toBe(`POST /api/bff/workspaces/${WORKSPACE_ID}/archive`);
  });

  it("offers restore only to the Owner of an archived workspace", () => {
    renderWith(workspace({ role: "owner", status: "archived" }));
    expect(screen.getByRole("heading", { name: "Restore this workspace" })).toBeTruthy();
    expect(screen.queryByText(/Archive this workspace/)).toBeNull();
    cleanup();
    renderWith(workspace({ role: "admin", status: "archived" }));
    expect(screen.queryByText(/Restore this workspace/)).toBeNull();
    cleanup();
    renderWith(workspace({ role: "owner" }));
    expect(screen.queryByText(/Restore this workspace/)).toBeNull();
  });

  it("asks before restoring, then reloads the workspace", async () => {
    const calls = stubFetch({
      [`POST /api/bff/workspaces/${WORKSPACE_ID}/restore`]: () => Response.json(workspace({ status: "active" })),
    });
    const reload = renderWith(workspace({ role: "owner", status: "archived" }));
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Restore workspace…" }));
    expect(calls).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Restore Flat 4" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls[0].key).toBe(`POST /api/bff/workspaces/${WORKSPACE_ID}/restore`);
  });

  it("shows the error and lets the Owner try again", async () => {
    stubFetch({
      [`POST /api/bff/workspaces/${WORKSPACE_ID}/restore`]: () =>
        Response.json({ code: "unknown_failure", detail: "Restore failed." }, { status: 500 }),
    });
    const reload = renderWith(workspace({ role: "owner", status: "archived" }));
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Restore workspace…" }));
    await user.click(screen.getByRole("button", { name: "Restore Flat 4" }));
    await waitFor(() => expect(screen.getByText("Restore failed.")).toBeTruthy());
    expect(reload).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "Restore Flat 4" }) as HTMLButtonElement).disabled).toBe(false);
  });
});
