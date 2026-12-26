// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { dialogs } from "@/lib/client/dialogs";
import { GroupContext } from "@/lib/client/group";
import type { Group, RecurringExpense, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { RecurringList } from "../recurring-list";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const API = `/api/bff/workspaces/${WORKSPACE_ID}`;
const LIST = `GET ${API}/groups/${GROUP_ID}/recurring-expenses`;
const PEOPLE = {
  data: [
    { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u2", display_name: "Sana", role: "member", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  ],
  next_cursor: null,
};

function item(id: string, title: string, overrides: Partial<RecurringExpense> = {}): RecurringExpense {
  return {
    id,
    group_id: GROUP_ID,
    created_by: "me",
    template: {
      title,
      description: null,
      category_id: "c1",
      amount: { amount: "3000", currency: "PKR" },
      payers: [{ user_id: "me", amount: "3000" }],
      split: { method: "equal", participants: [{ user_id: "me" }] },
    },
    rule: "monthly",
    interval: 1,
    start_date: "2027-01-01",
    end_date: null,
    next_occurrence: "2027-01-01",
    status: "active",
    skipped_dates: [],
    failure_count: 0,
    last_error_code: null,
    version: 1,
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    ...overrides,
  };
}

function routes(items: RecurringExpense[], extra: Record<string, (init: RequestInit) => Response> = {}) {
  return stubFetch({
    [LIST]: () => Response.json({ data: items, next_cursor: null }),
    [`GET ${API}/groups/${GROUP_ID}/participants?limit=100`]: () => Response.json(PEOPLE),
    ...extra,
  });
}

function show({
  ws = workspace({ role: "member" }),
  grp = group(),
  oversight = false,
}: { ws?: Workspace; grp?: Group; oversight?: boolean } = {}) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: grp, oversight, readQuery: "", reload: vi.fn() }}>
        <RecurringList />
      </GroupContext.Provider>
    </WorkspaceContext.Provider>,
  );
}

async function row(title: string) {
  return (await screen.findByText(title)).closest("li") as HTMLElement;
}

/** The row's action names: the Edit link and the buttons. */
function actions(tr: HTMLElement): string[] {
  return [...tr.querySelectorAll("a, button")].map((e) => e.textContent ?? "");
}

describe("recurring expenses list", () => {
  it("shows each template's schedule, dates, creator, status and failure", async () => {
    routes([
      item("r1", "Rent", { end_date: "2027-12-01", skipped_dates: ["2027-02-01"] }),
      item("r2", "Cleaner", { rule: "weekly", interval: 2, created_by: "gone", status: "paused" }),
      item("r3", "Deposit", { rule: "once", status: "ended", next_occurrence: null }),
      item("r4", "Water", { last_error_code: "something_new" }),
    ]);
    show();
    const rent = await row("Rent");
    for (const text of ["PKR 3,000", "Every month", "2027-01-01", "Ends on 2027-12-01", "Skipping 2027-02-01"]) {
      expect(rent.textContent).toContain(text);
    }
    await waitFor(() => expect(rent.textContent).toContain("Arslan"));
    const cleaner = await row("Cleaner");
    expect(cleaner.textContent).toContain("Every 2 weeks");
    expect(cleaner.textContent).toContain("Former participant");
    expect(cleaner.textContent).toContain("Paused");
    const deposit = await row("Deposit");
    expect(deposit.textContent).toContain("Once");
    expect(deposit.textContent).toContain("Ended");
    expect(deposit.textContent).not.toContain("2027-01-01");
    const water = await row("Water");
    expect(water.textContent).toContain("The last attempt could not be added. Check its details.");
    expect(water.textContent).not.toContain("something_new");
  });

  it("shows the empty state, and a failed load", async () => {
    routes([]);
    show();
    expect(await screen.findByText("No recurring or scheduled expenses yet.")).toBeTruthy();
    cleanup();
    routes([], { [LIST]: () => Response.json({ code: "service_unavailable" }, { status: 503 }) });
    show();
    expect((await screen.findByRole("alert")).textContent).toBe("The service is busy. Try again shortly.");
  });

  it("shows more pages", async () => {
    routes([], {
      [LIST]: () => Response.json({ data: [item("r1", "Rent")], next_cursor: "n1" }),
      [`${LIST}?cursor=n1`]: () => Response.json({ data: [item("r2", "Water")], next_cursor: null }),
    });
    show();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Water")).toBeTruthy();
  });

  it("sends no recurring request through oversight", () => {
    const calls = routes([]);
    show({ oversight: true });
    expect(screen.getByText("Recurring expenses aren't shown through oversight.")).toBeTruthy();
    expect(calls).toEqual([]);
  });

  it("offers each role and status its actions", async () => {
    const items = [
      item("r1", "Mine"),
      item("r2", "Theirs", { created_by: "u2" }),
      item("r3", "Paused one", { status: "paused" }),
      item("r4", "One-off", { rule: "once" }),
      item("r5", "Done", { status: "ended" }),
    ];
    routes(items);
    show();
    expect(actions(await row("Mine"))).toEqual(["Edit", "Pause", "Skip next", "Delete"]);
    expect(actions(await row("Theirs"))).toEqual([]);
    expect(actions(await row("Paused one"))).toEqual(["Edit", "Resume", "Delete"]);
    expect(actions(await row("One-off"))).toEqual(["Edit", "Pause", "Delete"]);
    expect(actions(await row("Done"))).toEqual([]);
    cleanup();

    routes(items);
    show({ ws: workspace({ role: "admin" }) });
    expect(actions(await row("Theirs"))).toEqual(["Pause", "Skip next", "Delete"]);
    cleanup();

    for (const options of [{ ws: workspace({ role: "viewer" }) }, { grp: group({ status: "archived" }) }]) {
      routes(items);
      show(options);
      expect(actions(await row("Mine"))).toEqual([]);
      cleanup();
    }
  });

  it.each([
    ["Pause", "pause", {}, undefined],
    ["Resume", "resume", { status: "paused" as const }, undefined],
    ["Skip next", "skip", {}, { date: "2027-01-01" }],
    ["Delete", "", {}, undefined],
  ])("%s calls the API and reads the list again", async (button, path, overrides, body) => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const key = path ? `POST ${API}/recurring-expenses/r1/${path}` : `DELETE ${API}/recurring-expenses/r1`;
    const calls = routes([item("r1", "Rent", overrides)], {
      [key]: () => (path ? Response.json(item("r1", "Rent")) : new Response(null, { status: 204 })),
    });
    show();
    await userEvent.setup().click(await screen.findByRole("button", { name: button }));
    await waitFor(() => expect(calls.filter((c) => c.key === LIST)).toHaveLength(2));
    expect(calls.find((c) => c.key === key)?.body).toEqual(body);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("asks before skipping, deleting or resuming a passed one-off, and does nothing when refused", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    const calls = routes([
      item("r1", "Rent"),
      item("r2", "Deposit", { rule: "once", status: "paused", start_date: "2020-01-01" }),
    ]);
    show();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Skip next" }));
    expect(confirm).toHaveBeenLastCalledWith(expect.objectContaining({ title: "Skip 2027-01-01?" }));
    await user.click(within(await row("Deposit")).getByRole("button", { name: "Resume" }));
    expect(confirm.mock.lastCall?.[0].text).toContain("Resuming ends Deposit without adding it");
    await user.click(within(await row("Rent")).getByRole("button", { name: "Delete" }));
    expect(confirm.mock.lastCall?.[0].text).toContain("Those already added stay.");
    expect(calls.filter((c) => !c.key.startsWith("GET"))).toEqual([]);
  });

  it("shows a refusal", async () => {
    routes([item("r1", "Rent")], {
      [`POST ${API}/recurring-expenses/r1/pause`]: () =>
        Response.json({ code: "recurring_ended", detail: "it has ended" }, { status: 409 }),
    });
    show();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Pause" }));
    expect((await screen.findByRole("alert")).textContent).toBe("it has ended");
  });
});
