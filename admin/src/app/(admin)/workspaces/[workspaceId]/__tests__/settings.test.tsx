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
