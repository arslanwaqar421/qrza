// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { dialogs } from "@/lib/client/dialogs";
import type { Debt, DebtDetail, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { DebtView } from "../[debtId]/debt-view";
import { DebtList } from "../debt-list";
import { MyBalancesCard } from "../my-balances";

const DEBT_ID = "7b1e4c2a-3d5f-4a6b-8c9d-0e1f2a3b4c5d";
const OTHER_DEBT_ID = "8c2f5d3b-4e6a-4b7c-9d0e-1f2a3b4c5d6e";
let search = "";
let debtId = DEBT_ID;

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));
vi.mock("next/navigation", () => ({
  useParams: () => ({ debtId }),
  useSearchParams: () => new URLSearchParams(search),
}));

afterEach(() => {
  cleanup();
  search = "";
  debtId = DEBT_ID;
});

const API = `/api/bff/workspaces/${WORKSPACE_ID}`;

function debt(overrides: Partial<Debt> = {}): Debt {
  return {
    id: DEBT_ID,
    group_id: GROUP_ID,
    expense_id: "e1",
    expense_title: "Dinner",
    debtor: { id: "u2", display_name: "Sana" },
    creditor: { id: "u3", display_name: "Bilal" },
    original: { amount: "1500.00", currency: "PKR" },
    current: { amount: "1500.00", currency: "PKR" },
    outstanding: { amount: "1000.00", currency: "PKR" },
    status: "partially_settled",
    created_at: "2026-12-10T10:00:00Z",
    settled_at: null,
    ...overrides,
  };
}

function detail(overrides: Partial<DebtDetail> = {}): DebtDetail {
  return {
    ...debt(),
    entries: [
      {
        entry_type: "origination",
        amount: "1500.00",
        outstanding_after: "1500.00",
        settlement_id: null,
        actor_id: "u3",
        created_at: "2026-12-10T10:00:00Z",
      },
      {
        entry_type: "settlement",
        amount: "-500.00",
        outstanding_after: "1000.00",
        settlement_id: "s1",
        actor_id: "u2",
        created_at: "2026-12-11T10:00:00Z",
      },
    ],
    settlements: [{ id: "s1", amount: "500.00", method: "jazzcash", status: "completed", created_at: "2026-12-11T10:00:00Z" }],
    ...overrides,
  };
}

function wrap(children: ReactNode, ws: Workspace = workspace()) {
  return <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>{children}</WorkspaceContext.Provider>;
}

describe("debt list", () => {
  it("lists the user's debts with group names and filters by side", async () => {
    const calls = stubFetch({
      [`GET ${API}/debts?limit=100`]: () =>
        Response.json({ data: [debt({ debtor: { id: "me", display_name: "Arslan" } })], next_cursor: null }),
      [`GET ${API}/debts?limit=100&role=creditor`]: () => Response.json({ data: [], next_cursor: null }),
      [`GET ${API}/groups?limit=100`]: () =>
        Response.json({ data: [{ id: GROUP_ID, name: "Hunza trip" }], next_cursor: null }),
    });
    render(wrap(<DebtList />));
    const link = await screen.findByRole("link", { name: "You owe Bilal" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/debts/${DEBT_ID}`);
    expect(await screen.findByText(/for Dinner in Hunza trip/)).toBeTruthy();
    expect(screen.getByText("PKR 1,000.00")).toBeTruthy();
    await userEvent.setup().selectOptions(screen.getByLabelText("Side"), "creditor");
    expect(await screen.findByText("No debts here.")).toBeTruthy();
    expect(calls.map((c) => c.key)).toContain(`GET ${API}/debts?limit=100&role=creditor`);
  });

  it("narrows to one group without loading group names", async () => {
    const calls = stubFetch({
      [`GET ${API}/debts?limit=100&group_id=${GROUP_ID}`]: () => Response.json({ data: [debt()], next_cursor: "c1" }),
      [`GET ${API}/debts?limit=100&group_id=${GROUP_ID}&cursor=c1`]: () =>
        Response.json({ data: [debt({ id: "d2", expense_title: "Fuel" })], next_cursor: null }),
    });
    render(wrap(<DebtList groupId={GROUP_ID} />));
    expect(await screen.findByRole("link", { name: "Sana owes Bilal" })).toBeTruthy();
    expect(calls.map((c) => c.key)).toEqual([`GET ${API}/debts?limit=100&group_id=${GROUP_ID}`]);
    await userEvent.setup().click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByText(/for Fuel/)).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Sana owes Bilal" })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });
});

describe("my balances", () => {
  it("shows totals and the net with each person", async () => {
    stubFetch({
      [`GET ${API}/balances/me`]: () =>
        Response.json({
          currency: "PKR",
          owed_to_me: "2500.00",
          i_owe: "1000.00",
          net: "1500.00",
          people: [
            { person: { id: "u2", display_name: "Sana" }, net: "2500.00" },
            { person: { id: "u3", display_name: "Bilal" }, net: "-1000.00" },
          ],
        }),
    });
    render(wrap(<MyBalancesCard />));
    const totals = await screen.findByRole("region", { name: "Your balances" });
    expect(totals.textContent).toContain("Overall, you get back");
    expect(totals.textContent).toContain("PKR 1,500");
    const people = within(screen.getByRole("region", { name: "People" })).getAllByRole("listitem");
    expect(people.map((row) => row.textContent)).toEqual([
      expect.stringContaining("owes you PKR 2,500.00"),
      expect.stringContaining("you owe PKR 1,000.00"),
    ]);
  });
});

describe("settling with one person", () => {
  const me = { id: "me", display_name: "Arslan" };
  const bilal = { id: "u3", display_name: "Bilal" };
  const pkr = (amount: string) => ({ amount, currency: "PKR" });
  const list = (data: unknown[]) => () => Response.json({ data, next_cursor: null });
  const OPEN = `GET ${API}/debts?counterparty_id=u3&status=open&limit=100`;
  const PARTLY = `GET ${API}/debts?counterparty_id=u3&status=partially_settled&limit=100`;
  const bills = {
    [`GET ${API}/balances/me`]: () =>
      Response.json({
        currency: "PKR",
        owed_to_me: "0.00",
        i_owe: "360.00",
        net: "-360.00",
        people: [{ person: bilal, net: "-360.00" }],
      }),
    [OPEN]: list([
      debt({ id: "d2", expense_title: "Fuel", debtor: me, creditor: bilal, outstanding: pkr("100.00"), created_at: "2026-12-12T10:00:00Z" }),
      debt({ id: "d3", expense_title: "Tea", debtor: bilal, creditor: me, outstanding: pkr("40.00") }),
      debt({ id: "d4", group_id: "old", debtor: me, creditor: bilal, outstanding: pkr("9.00") }),
    ]),
    [PARTLY]: list([debt({ id: "d1", debtor: me, creditor: bilal, outstanding: pkr("300.00") })]),
    [`GET ${API}/settlements?status=pending&limit=100`]: list([{ id: "s0", debt_id: "d1", amount: pkr("50.00") }]),
    [`GET ${API}/groups?limit=100`]: list([
      { id: GROUP_ID, name: "Hunza trip", status: "active" },
      { id: "old", name: "Old", status: "archived" },
    ]),
    [`GET ${API}/users/u3/payment-accounts`]: () => Response.json({ items: [] }),
  };

  it("pays every bill at once, the oldest first, less what waits and what is archived", async () => {
    const toast = vi.spyOn(dialogs, "toast").mockImplementation(() => {});
    const onRecorded = vi.fn();
    let answers = 0;
    const calls = stubFetch({
      ...bills,
      [`POST ${API}/settlements/batch`]: () =>
        (answers += 1) === 1
          ? Response.json({ code: "internal" }, { status: 500 })
          : Response.json({ data: [{ id: "s1", status: "pending" }] }, { status: 201 }),
    });
    render(wrap(<MyBalancesCard onRecorded={onRecorded} />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Pay Bilal" }));
    const amount = await screen.findByLabelText<HTMLInputElement>("Amount (PKR)");
    expect(amount.value).toBe("350.00");
    expect(screen.getByText("PKR 50.00 more is waiting for Bilal to confirm.")).toBeTruthy();
    expect(screen.getByText(/Bilal also owes you PKR 40.00/)).toBeTruthy();
    expect(screen.getByText("Pays every bill:")).toBeTruthy();

    await user.clear(amount);
    await user.type(amount, "350.01");
    expect(screen.getByText(/That's more than the PKR 350.00 left to pay/)).toBeTruthy();
    await user.clear(amount);
    await user.type(amount, "270");
    const pays = within(screen.getByRole("region", { name: "What it pays" })).getAllByRole("listitem");
    expect(pays.map((row) => row.textContent)).toEqual(["DinnerPKR 250.00", "FuelPKR 20.00of PKR 100.00"]);

    await user.selectOptions(screen.getByLabelText("How it was paid"), "cash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(onRecorded).toHaveBeenCalledOnce());
    expect(toast).toHaveBeenCalledWith("Recorded. It counts once Bilal confirms it.");
    const posts = calls.filter((c) => c.key.startsWith("POST"));
    expect(posts).toHaveLength(2);
    expect(posts[1].body).toEqual({
      items: [
        { debt_id: "d1", amount: pkr("250.00") },
        { debt_id: "d2", amount: pkr("20.00") },
      ],
      method: "cash",
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("switches to money owed the other way", async () => {
    stubFetch(bills);
    render(wrap(<MyBalancesCard />, workspace({ role: "viewer" })));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Pay Bilal" }));
    expect(await screen.findByText(/Viewers can't see payment accounts/)).toBeTruthy();
    await user.click(await screen.findByRole("button", { name: "Record money from Bilal" }));
    expect(screen.getByLabelText<HTMLInputElement>("Amount (PKR)").value).toBe("40.00");
    expect(screen.getByText(/Bilal owes you/).textContent).toContain("PKR 40.00 for Tea.");
  });
});

describe("debt detail", () => {
  it("shows the ledger and payments", async () => {
    stubFetch({ [`GET ${API}/debts/${DEBT_ID}`]: () => Response.json(detail()) });
    render(wrap(<DebtView />, workspace({ role: "member" })));
    expect(await screen.findByRole("heading", { name: "Sana owes Bilal" })).toBeTruthy();
    const ledger = screen.getAllByRole("table")[0];
    expect(within(ledger).getByText("-PKR 500.00")).toBeTruthy();
    expect(within(ledger).getByText(/by Sana/)).toBeTruthy();
    expect(screen.getByText("JazzCash")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Write off/ })).toBeNull();
  });

  it("lets the Owner write a debt off only after confirming", async () => {
    let writtenOff = false;
    const calls = stubFetch({
      [`GET ${API}/debts/${DEBT_ID}`]: () =>
        Response.json(writtenOff ? detail({ status: "written_off", outstanding: { amount: "0.00", currency: "PKR" } }) : detail()),
      [`POST ${API}/debts/${DEBT_ID}/write-off`]: () => {
        writtenOff = true;
        return Response.json(detail({ status: "written_off" }));
      },
    });
    render(wrap(<DebtView />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Write off this debt…" }));
    expect(screen.getByText(/Write off PKR 1,000.00 that Sana still owes Bilal\?/)).toBeTruthy();
    const confirm = screen.getByRole("button", { name: "Write off PKR 1,000.00" });
    expect((confirm as HTMLButtonElement).disabled).toBe(true);
    await user.click(screen.getByLabelText(/I understand/));
    await user.click(confirm);
    expect((await screen.findByRole("status")).textContent).toBe("The debt is written off.");
    expect(calls.filter((c) => c.key.startsWith("POST")).map((c) => c.key)).toEqual([
      `POST ${API}/debts/${DEBT_ID}/write-off`,
    ]);
    await waitFor(() => expect(screen.queryByRole("button", { name: /Write off/ })).toBeNull());
    expect(screen.getByText("Written off")).toBeTruthy();
  });

  it("cancelling the confirmation sends nothing", async () => {
    const calls = stubFetch({ [`GET ${API}/debts/${DEBT_ID}`]: () => Response.json(detail()) });
    render(wrap(<DebtView />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Write off this debt…" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Write off this debt…" })).toBeTruthy();
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });

  it("shows the API's refusal", async () => {
    stubFetch({
      [`GET ${API}/debts/${DEBT_ID}`]: () => Response.json(detail()),
      [`POST ${API}/debts/${DEBT_ID}/write-off`]: () =>
        Response.json({ code: "pending_settlements_exist" }, { status: 409 }),
    });
    render(wrap(<DebtView />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Write off this debt…" }));
    await user.click(screen.getByLabelText(/I understand/));
    await user.click(screen.getByRole("button", { name: "Write off PKR 1,000.00" }));
    expect((await screen.findByRole("alert")).textContent).toContain("waiting for an answer");
  });

  it.each([
    ["the Owner's own debt", detail({ debtor: { id: "me", display_name: "Arslan" } })],
    ["a settled debt", detail({ status: "settled" })],
  ])("offers no write-off for %s", async (_label, body) => {
    stubFetch({ [`GET ${API}/debts/${DEBT_ID}`]: () => Response.json(body) });
    render(wrap(<DebtView />));
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("button", { name: /Write off/ })).toBeNull();
  });

  it("explains why a debt with a pending payment can't be written off yet", async () => {
    stubFetch({
      [`GET ${API}/debts/${DEBT_ID}`]: () =>
        Response.json(
          detail({ settlements: [{ id: "s2", amount: "200.00", method: "cash", status: "pending", created_at: "2026-12-12T10:00:00Z" }] }),
        ),
    });
    render(wrap(<DebtView />));
    expect(await screen.findByText(/waiting for an answer, so it can't be written off/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Write off/ })).toBeNull();
  });

  it("reads through oversight read-only for an Owner viewing as admin", async () => {
    search = "view=oversight";
    const calls = stubFetch({ [`GET ${API}/debts/${DEBT_ID}?oversight=true`]: () => Response.json(detail()) });
    render(wrap(<DebtView />));
    expect(await screen.findByText(/viewing this debt as a workspace admin/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Write off/ })).toBeNull();
    expect(calls[0].key).toBe(`GET ${API}/debts/${DEBT_ID}?oversight=true`);
  });
});

describe("debt detail reused for another debt", () => {
  it("carries neither an open confirmation nor a result over to the next debt", async () => {
    stubFetch({
      [`GET ${API}/debts/${DEBT_ID}`]: () => Response.json(detail()),
      [`GET ${API}/debts/${OTHER_DEBT_ID}`]: () =>
        Response.json(detail({ id: OTHER_DEBT_ID, outstanding: { amount: "300.00", currency: "PKR" } })),
    });
    const view = render(wrap(<DebtView />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Write off this debt…" }));
    await user.click(screen.getByLabelText(/I understand/));
    // Next.js shows the same page component for another debt id.
    debtId = OTHER_DEBT_ID;
    view.rerender(wrap(<DebtView />));
    await waitFor(() => expect(document.querySelector(".hero")?.textContent).toBe("PKR 300"));
    expect(screen.getByRole("button", { name: "Write off this debt…" })).toBeTruthy();
    expect(screen.queryByLabelText(/I understand/)).toBeNull();
  });
});
