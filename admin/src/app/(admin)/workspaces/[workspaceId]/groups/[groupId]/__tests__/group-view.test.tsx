// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import type { Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { GroupView } from "../group-view";

let search = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  useParams: () => ({ groupId: GROUP_ID }),
  useSearchParams: () => new URLSearchParams(search),
}));

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  search = "";
});

const URL_BASE = `/api/bff/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}`;

function renderAs(ws: Workspace) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupView />
    </WorkspaceContext.Provider>,
  );
}

describe("group view", () => {
  it("lets a manager rename the group", async () => {
    const calls = stubFetch({
      [`GET ${URL_BASE}`]: () => Response.json(group()),
      [`PATCH ${URL_BASE}`]: () => Response.json(group({ name: "Skardu trip" })),
    });
    renderAs(workspace({ role: "member" }));
    const name = await screen.findByLabelText("Name");
    const user = userEvent.setup();
    await user.clear(name);
    await user.type(name, "Skardu trip");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("PATCH"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("PATCH"))?.body).toEqual({ name: "Skardu trip" });
  });

  it("takes the description on one line, as the API refuses line breaks there", async () => {
    stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group()) });
    renderAs(workspace({ role: "member" }));
    await screen.findByLabelText("Name");
    expect(screen.getByLabelText("Description").tagName).toBe("INPUT");
  });

  it("reads through oversight read-only for an Admin", async () => {
    search = "view=oversight";
    stubFetch({ [`GET ${URL_BASE}?oversight=true`]: () => Response.json(group({ is_manager: true })) });
    renderAs(workspace({ role: "admin" }));
    expect(await screen.findByText(/viewing this group as a workspace admin/)).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Group details" })).toBeNull();
  });

  it("ignores the oversight flag for a member", async () => {
    search = "view=oversight";
    const calls = stubFetch({ [`GET ${URL_BASE}`]: () => Response.json(group({ is_manager: false })) });
    renderAs(workspace({ role: "member" }));
    await screen.findByRole("heading", { name: "Hunza trip" });
    expect(calls[0].key).toBe(`GET ${URL_BASE}`);
  });
});
