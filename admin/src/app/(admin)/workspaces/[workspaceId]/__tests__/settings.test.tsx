// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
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
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const calls = stubFetch({
      [`PATCH /api/bff/workspaces/${WORKSPACE_ID}`]: () => Response.json(workspace({ oversight_enabled: true })),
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
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const calls = stubFetch({});
    renderWith(workspace({ role: "owner" }));
    await userEvent.setup().click(screen.getByRole("button", { name: "Turn oversight on" }));
    expect(calls).toHaveLength(0);
    confirm.mockRestore();
  });

  it("turns it off without asking", async () => {
    const calls = stubFetch({
      [`PATCH /api/bff/workspaces/${WORKSPACE_ID}`]: () => Response.json(workspace({ oversight_enabled: false })),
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
    const name = screen.getByLabelText("Name");
    await user.clear(name);
    await user.type(name, "Flat 5");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(reload).toHaveBeenCalled());
    expect(calls[0].body).toEqual({ name: "Flat 5" });
    expect(screen.queryByText(/Archive this workspace/)).toBeNull();
  });

  it("shows a read-only view to a member", () => {
    renderWith(workspace({ role: "member", description: "Shared flat" }));
    expect(screen.queryByRole("form", { name: "Workspace settings" })).toBeNull();
    expect(screen.getByText("Shared flat")).toBeTruthy();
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
});
