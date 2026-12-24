// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import type { GroupReport as Report, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { GroupReport } from "../group-report";
import { GroupShell } from "../group-view";

let search = "";
vi.mock("next/navigation", () => ({
  useParams: () => ({ groupId: GROUP_ID }),
  useSearchParams: () => new URLSearchParams(search),
  usePathname: () => `/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/report`,
}));

afterEach(() => {
  cleanup();
  search = "";
});

const GROUP = `GET /api/bff/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}`;
const REPORT = `GET /api/bff/workspaces/${WORKSPACE_ID}/reports/groups/${GROUP_ID}`;

function report(): Report {
  const spent = { expense_count: 1, amount: "300.00" };
  return {
    from: "2025-12-25",
    to: "2026-12-24",
    currency: "PKR",
    group_id: GROUP_ID,
    totals: spent,
    by_month: [{ month: "2026-12", ...spent }],
    by_category: [{ category: { id: "c1", name: null }, ...spent }],
    people: [
      { person: { id: "u1", display_name: "Ayesha" }, paid: "300.00", share: "150.00", net: "150.00" },
      { person: { id: "u2", display_name: null }, paid: "0.00", share: "150.00", net: "-150.00" },
    ],
  };
}

function renderAs(ws: Workspace) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupShell>
        <GroupReport />
      </GroupShell>
    </WorkspaceContext.Provider>,
  );
}

describe("group report", () => {
  it("shows the group's figures and each person's, without oversight", async () => {
    const calls = stubFetch({
      [GROUP]: () => Response.json(group({ status: "archived" })),
      [REPORT]: () => Response.json(report()),
    });
    renderAs(workspace({ role: "viewer" }));
    const people = await screen.findByRole("table", { name: "By person" });
    expect(within(people).getByRole("rowheader", { name: "Ayesha" })).toBeTruthy();
    expect(within(people).getByRole("rowheader", { name: "Former participant" })).toBeTruthy();
    expect(within(people).getByText("PKR 150.00 more than share")).toBeTruthy();
    expect(within(people).getByText("PKR 150.00 less than share")).toBeTruthy();
    expect(screen.getByRole("table", { name: "By month" })).toBeTruthy();
    expect(screen.getByRole("table", { name: "By category" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Report" }).getAttribute("aria-current")).toBe("page");
    expect(calls.map((c) => c.key)).toEqual([GROUP, REPORT]);
  });

  it("reads through oversight and keeps that view on the tabs", async () => {
    search = "view=oversight";
    const calls = stubFetch({
      [`${GROUP}?oversight=true`]: () => Response.json(group()),
      [`${REPORT}?oversight=true`]: () => Response.json(report()),
    });
    renderAs(workspace({ role: "admin", oversight_enabled: true }));
    await screen.findByRole("table", { name: "By person" });
    expect(screen.getByRole("link", { name: "Report" }).getAttribute("href")).toBe(
      `/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/report?view=oversight`,
    );
    expect(calls.map((c) => c.key)).toEqual([`${GROUP}?oversight=true`, `${REPORT}?oversight=true`]);
  });

  it("exports this group's report", async () => {
    const post = `POST /api/bff/workspaces/${WORKSPACE_ID}/exports`;
    const calls = stubFetch({
      [GROUP]: () => Response.json(group()),
      [REPORT]: () => Response.json(report()),
      [post]: () => Response.json({ export_id: "e1" }, { status: 202 }),
    });
    renderAs(workspace({ role: "member" }));
    await screen.findByRole("table", { name: "By person" });
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeTruthy();
    await userEvent.setup().click(screen.getByRole("button", { name: "Export PDF" }));
    expect(calls.at(-1)).toEqual({
      key: post,
      body: { scope: "group", format: "pdf", filters: { from: "2025-12-25", to: "2026-12-24", group_id: GROUP_ID } },
    });
  });
});
