// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { Group, Participant } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { Balances } from "../balances";
import { Participants } from "../participants";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  replace.mockReset();
});

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}`;
const PEOPLE: Participant[] = [
  { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  { user_id: "u2", display_name: "Sana", role: "member", status: "active", joined_at: "2026-12-02T00:00:00Z" },
  { user_id: "u4", display_name: "Old", role: "member", status: "left", joined_at: "2026-12-02T00:00:00Z" },
];
const MEMBERS = [
  { id: "me", display_name: "Arslan", role: "owner", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  { id: "u2", display_name: "Sana", role: "member", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  { id: "u3", display_name: "Bilal", role: "member", status: "active", joined_at: "2026-12-01T00:00:00Z" },
];

function wrap(children: ReactNode, g: Group = group(), oversight = false) {
  return (
    <WorkspaceContext.Provider value={{ workspace: workspace(), reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: g, oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}>
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

describe("participants", () => {
  it("adds a workspace member who isn't in the group yet", async () => {
    const onChanged = vi.fn();
    const calls = stubFetch({
      [`GET ${BASE}/participants?limit=200`]: () => Response.json({ items: PEOPLE, next_offset: null }),
      [`GET /api/bff/workspaces/${WORKSPACE_ID}/members?limit=200`]: () => Response.json({ items: MEMBERS, next_offset: null }),
      [`POST ${BASE}/participants`]: () => Response.json(PEOPLE[1], { status: 201 }),
    });
    render(wrap(<Participants onChanged={onChanged} />));
    await screen.findByText("Sana");
    expect(screen.queryByText("Old")).toBeNull();
    const form = await screen.findByRole("form", { name: "Add participant" });
    const options = within(form).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["Choose a member", "Bilal"]);
    const user = userEvent.setup();
    await user.selectOptions(within(form).getByRole("combobox"), "u3");
    await user.click(within(form).getByRole("button", { name: "Add" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(calls.find((c) => c.key === `POST ${BASE}/participants`)?.body).toEqual({ user_id: "u3" });
  });

  it("offers no changes through oversight", async () => {
    stubFetch({
      [`GET ${BASE}/participants?oversight=true&limit=200`]: () => Response.json({ items: PEOPLE, next_offset: null }),
    });
    render(wrap(<Participants onChanged={vi.fn()} />, group(), true));
    await screen.findByText("Sana");
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Leave group" })).toBeNull();
  });

  it("leaves the group and goes back to the list", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    stubFetch({
      [`GET ${BASE}/participants?limit=200`]: () => Response.json({ items: PEOPLE, next_offset: null }),
      [`POST ${BASE}/leave`]: () => new Response(null, { status: 204 }),
    });
    render(wrap(<Participants onChanged={vi.fn()} />, group({ is_manager: false })));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Leave group" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith(`/workspaces/${WORKSPACE_ID}/groups`));
  });
});

describe("balances", () => {
  it("says who owes and who is owed, leaving out settled people", async () => {
    stubFetch({
      [`GET ${BASE}/balances`]: () =>
        Response.json({
          currency: "PKR",
          items: [
            { user_id: "me", display_name: "Arslan", net: "1500.00" },
            { user_id: "u2", display_name: "Sana", net: "-1500.00" },
            { user_id: "u3", display_name: "Bilal", net: "0.00" },
          ],
        }),
    });
    render(wrap(<Balances round={0} />));
    expect(await screen.findByText("is owed PKR 1,500.00")).toBeTruthy();
    expect(screen.getByText("owes PKR 1,500.00")).toBeTruthy();
    expect(screen.queryByText("Bilal")).toBeNull();
  });

  it("says when everyone is settled", async () => {
    stubFetch({ [`GET ${BASE}/balances`]: () => Response.json({ currency: "PKR", items: [] }) });
    render(wrap(<Balances round={0} />));
    expect(await screen.findByText("Everyone is settled up.")).toBeTruthy();
  });
});
