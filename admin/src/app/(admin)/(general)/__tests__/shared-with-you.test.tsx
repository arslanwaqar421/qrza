// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { stubFetch, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { GROUP_ID, sharedGroup } from "@/lib/client/__tests__/group-fixture";

import { SharedWithYou } from "../shared-with-you";

afterEach(cleanup);

const SHARED = "GET /api/bff/me/shared-groups?limit=100";

describe("SharedWithYou", () => {
  it("links to each group shared with the person and says where they stand", async () => {
    stubFetch({
      [SHARED]: () =>
        Response.json({
          data: [
            sharedGroup(),
            sharedGroup({ group_id: "g2", group_name: "Old flat", net: "20.00", group_status: "archived" }),
            sharedGroup({ group_id: "g3", group_name: "Lunch", net: "0.00" }),
          ],
          next_cursor: null,
        }),
    });
    render(<SharedWithYou />);
    const link = await screen.findByRole("link", { name: "Hunza trip" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}`);
    expect(screen.getByText("Shared by Ayesha · You owe PKR 1,500.00")).toBeTruthy();
    expect(screen.getByText("Shared by Ayesha · You get back PKR 20.00 · archived")).toBeTruthy();
    expect(screen.getByText("Shared by Ayesha · Settled up")).toBeTruthy();
  });

  it("shows nothing when nothing is shared", async () => {
    const calls = stubFetch({ [SHARED]: () => Response.json({ data: [], next_cursor: null }) });
    const { container } = render(<SharedWithYou />);
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(container.textContent).toBe("");
  });

  it("says so when the shared groups can't be read, since there is no other way in", async () => {
    stubFetch({ [SHARED]: () => Response.json({ code: "api_unreachable" }, { status: 502 }) });
    render(<SharedWithYou />);
    expect((await screen.findByRole("alert")).textContent).toMatch(/can't be reached/);
  });
});
