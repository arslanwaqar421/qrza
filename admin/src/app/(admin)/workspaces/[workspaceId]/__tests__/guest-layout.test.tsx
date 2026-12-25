// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { GROUP_ID, sharedGroup } from "@/lib/client/__tests__/group-fixture";
import { useWorkspace } from "@/lib/client/workspace";

import WorkspaceLayout from "../layout";

const BASE = `/workspaces/${WORKSPACE_ID}`;
let pathname = "";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  useParams: () => ({ workspaceId: WORKSPACE_ID }),
  usePathname: () => pathname,
}));
vi.mock("@/lib/client/notifications", async (original) => ({
  ...(await original<typeof import("@/lib/client/notifications")>()),
  useUnread: () => ({ load: { state: "loading" }, reload: () => {} }),
}));
vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Bilal" }) }));

afterEach(cleanup);

const SHARED = "GET /api/bff/me/shared-groups?limit=100";

function Page() {
  const { workspace } = useWorkspace();
  return <p>{`${workspace.role} ${workspace.base_currency} ${workspace.settlement_policy}`}</p>;
}

describe("a guest in a workspace", () => {
  it("opens their group without the workspace's sections", async () => {
    pathname = `${BASE}/groups/${GROUP_ID}`;
    const calls = stubFetch({ [SHARED]: () => Response.json({ data: [sharedGroup()], next_cursor: null }) });
    render(<WorkspaceLayout><Page /></WorkspaceLayout>);
    expect(await screen.findByText("external PKR recipient_confirmation")).toBeTruthy();
    expect(screen.queryByRole("navigation", { name: "Workspace" })).toBeNull();
    // Nothing else of the workspace is even asked for.
    expect(calls.map((c) => c.key)).toEqual([`GET /api/bff/workspaces/${WORKSPACE_ID}`, SHARED]);
  });

  it("is shown the way to their groups on any other page of the workspace", async () => {
    pathname = `${BASE}/members`;
    stubFetch({ [SHARED]: () => Response.json({ data: [sharedGroup()], next_cursor: null }) });
    render(<WorkspaceLayout><Page /></WorkspaceLayout>);
    const link = await screen.findByRole("link", { name: "Hunza trip" });
    expect(link.getAttribute("href")).toBe(`${BASE}/groups/${GROUP_ID}`);
    expect(screen.queryByText(/^external/)).toBeNull();
  });

  it("finds nothing when no group there is shared with them", async () => {
    pathname = BASE;
    stubFetch({
      [SHARED]: () => Response.json({ data: [sharedGroup({ workspace_id: "w2" })], next_cursor: null }),
    });
    render(<WorkspaceLayout><Page /></WorkspaceLayout>);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
