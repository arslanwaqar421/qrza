// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { Group } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { Expenses } from "../expenses";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

// The form itself is tested elsewhere; here only what adding does to the list matters.
vi.mock("../expenses/expense-form", () => ({
  ExpenseForm: ({ onAdded }: { onAdded: (expense: { id: string }) => void }) => (
    <button type="button" onClick={() => onAdded({ id: "new" })}>
      Save expense
    </button>
  ),
}));

afterEach(cleanup);

const BASE = `/api/bff/workspaces/${WORKSPACE_ID}`;
const LIST = `GET ${BASE}/groups/${GROUP_ID}/expenses?limit=100`;
const FILTERED = `${LIST}&q=dinner&paid_by=u-sara&category_id=c-food&from=2026-12-01&to=2026-12-31`;

function expense(id: string, title: string) {
  return {
    id,
    title,
    expense_date: "2026-12-20",
    status: "posted",
    created_by: { id: "me", display_name: "Arslan" },
    amount: { currency: "PKR", amount: "500.00" },
  };
}

function page(titles: string[], next: string | null = null) {
  return () => Response.json({ data: titles.map((title) => expense(title, title)), next_cursor: next });
}

const pickers = (readQuery = "?") => ({
  [`GET ${BASE}/groups/${GROUP_ID}/participants${readQuery}${readQuery === "?" ? "" : "&"}limit=100`]: () =>
    Response.json({ data: [{ user_id: "u-sara", display_name: "Sara" }], next_cursor: null }),
  [`GET ${BASE}/categories?limit=100`]: () =>
    Response.json({ data: [{ id: "c-food", name: "Food" }], next_cursor: null }),
});

function renderList({ oversight = false, role = "member", value = group() } = {}) {
  const ws = workspace({ role: role as "member" | "external" });
  const current: Group = value;
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider
        value={{ group: current, oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}
      >
        <Expenses onAdded={vi.fn()} />
      </GroupContext.Provider>
    </WorkspaceContext.Provider>,
  );
  return userEvent.setup();
}

const listReads = (calls: { key: string }[]) => calls.map((c) => c.key).filter((k) => k.includes("/expenses"));

async function fillAll(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByRole("option", { name: "Sara" });
  await screen.findByRole("option", { name: "Food" });
  await user.type(screen.getByRole("searchbox", { name: "Search" }), "  dinner ");
  await user.click(screen.getByText("Filter"));
  await user.selectOptions(screen.getByLabelText("Paid by"), "u-sara");
  await user.selectOptions(screen.getByLabelText("Category"), "c-food");
  fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-12-01" } });
  fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-12-31" } });
}

describe("group expense search and filters", () => {
  it("searches with trimmed text, and does not send blank text", async () => {
    const calls = stubFetch({ ...pickers(), [LIST]: page(["Lunch"]), [`${LIST}&q=dinner`]: page(["Dinner"]) });
    const user = renderList();
    await screen.findByRole("link", { name: "Lunch" });
    const box = screen.getByRole<HTMLInputElement>("searchbox", { name: "Search" });
    expect(box.maxLength).toBe(120);

    await user.type(box, "   {Enter}");
    await waitFor(() => expect(listReads(calls)).toEqual([LIST, LIST]));

    await user.clear(box);
    await user.type(box, " dinner {Enter}");
    expect(await screen.findByRole("link", { name: "Dinner" })).toBeTruthy();
  });

  it.each([
    ["Paid by", "paid_by=u-sara", "u-sara"],
    ["Category", "category_id=c-food", "c-food"],
    ["From", "from=2026-12-01", "2026-12-01"],
    ["To", "to=2026-12-31", "2026-12-31"],
  ])("filters by %s alone", async (label, parameter, value) => {
    stubFetch({ ...pickers(), [LIST]: page(["Lunch"]), [`${LIST}&${parameter}`]: page(["Match"]) });
    const user = renderList();
    await screen.findByRole("option", { name: "Sara" });
    await screen.findByRole("option", { name: "Food" });
    await user.click(screen.getByText("Filter"));
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByRole("link", { name: "Match" })).toBeTruthy();
  });

  it("combines them, starts from the first page and keeps them on Show more and after adding", async () => {
    const calls = stubFetch({
      ...pickers(),
      [LIST]: page(["Lunch"], "p2"),
      [`${LIST}&cursor=p2`]: page(["Older"]),
      [FILTERED]: page(["Dinner"], "f2"),
      [`${FILTERED}&cursor=f2`]: page(["Old dinner"]),
    });
    const user = renderList();
    await user.click(await screen.findByRole("button", { name: "Show more" }));
    await screen.findByRole("link", { name: "Older" });

    await fillAll(user);
    await user.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByRole("link", { name: "Dinner" });
    expect(screen.queryByRole("link", { name: "Older" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByRole("link", { name: "Old dinner" })).toBeTruthy();

    calls.length = 0;
    await user.click(screen.getByRole("button", { name: "Add expense" }));
    await user.click(screen.getByRole("button", { name: "Save expense" }));
    await waitFor(() => expect(listReads(calls)).toEqual([FILTERED]));
  });

  it("refuses a start date after the end date and sends nothing", async () => {
    const calls = stubFetch({ ...pickers(), [LIST]: page(["Lunch"]) });
    const user = renderList();
    await screen.findByRole("link", { name: "Lunch" });
    await user.click(screen.getByText("Filter"));
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-12-31" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2026-12-01" } });
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(screen.getByRole("alert").textContent).toBe("The start date must be on or before the end date.");
    expect(listReads(calls)).toEqual([LIST]);
  });

  it("says nothing matched, and Clear shows the full list again", async () => {
    stubFetch({ ...pickers(), [LIST]: page(["Lunch"]), [`${LIST}&q=zzz`]: page([]) });
    const user = renderList();
    const box = screen.getByRole<HTMLInputElement>("searchbox", { name: "Search" });
    await user.type(box, "zzz{Enter}");
    expect(await screen.findByText("No expenses match.")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Clear" }));
    expect(await screen.findByRole("link", { name: "Lunch" })).toBeTruthy();
    expect(box.value).toBe("");
  });

  it("says there are no expenses yet when nothing is searched", async () => {
    stubFetch({ ...pickers(), [LIST]: page([]) });
    renderList();
    expect(await screen.findByText("No expenses yet.")).toBeTruthy();
    expect(screen.getByRole("searchbox", { name: "Search" })).toBeTruthy();
  });

  it("keeps working when the participants, categories or list fail to load", async () => {
    const calls = stubFetch({ [`${LIST}&q=dinner`]: page(["Dinner"]) });
    const user = renderList({ role: "external", value: group({ status: "archived" }) });
    // The unfiltered list is not stubbed, so it fails; the search stays.
    expect(await screen.findByText(/./, { selector: ".fail" })).toBeTruthy();
    await user.type(screen.getByRole("searchbox", { name: "Search" }), "dinner{Enter}");
    expect(await screen.findByRole("link", { name: "Dinner" })).toBeTruthy();
    expect(listReads(calls)).toEqual([LIST, `${LIST}&q=dinner`]);
  });

  it("keeps the oversight parameter on the list and participant reads", async () => {
    const list = `GET ${BASE}/groups/${GROUP_ID}/expenses?oversight=true&limit=100`;
    stubFetch({
      ...pickers("?oversight=true"),
      [list]: page(["Lunch"]),
      [`${list}&paid_by=u-sara`]: page(["Match"]),
    });
    const user = renderList({ oversight: true });
    await screen.findByRole("option", { name: "Sara" });
    await user.click(screen.getByText("Filter"));
    await user.selectOptions(screen.getByLabelText("Paid by"), "u-sara");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByRole("link", { name: "Match" })).toBeTruthy();
  });
});
