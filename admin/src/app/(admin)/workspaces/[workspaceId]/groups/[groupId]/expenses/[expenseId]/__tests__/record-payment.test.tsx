// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { dialogs } from "@/lib/client/dialogs";
import { GroupContext } from "@/lib/client/group";
import type { Expense, ExpenseDebt, Group, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { RecordPayment } from "../record-payment";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const API = `/api/bff/workspaces/${WORKSPACE_ID}`;
const PEOPLE = {
  data: [
    { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u2", display_name: "Sana", role: "member", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u3", display_name: "Bilal", role: "member", status: "active", joined_at: "2026-12-01T00:00:00Z" },
  ],
  next_cursor: null,
};

function debt(overrides: Partial<ExpenseDebt> = {}): ExpenseDebt {
  return { id: "d1", debtor_id: "me", creditor_id: "u2", original: "1200.00", outstanding: "1200.00", status: "open", ...overrides };
}

function expense(debts: ExpenseDebt[] = [debt()], overrides: Partial<Expense> = {}): Expense {
  return {
    id: "e1",
    group_id: GROUP_ID,
    status: "active",
    title: "Dinner",
    amount: { amount: "3000.00", currency: "PKR" },
    category: { id: "c1", name: "Food" },
    expense_date: "2026-12-17",
    split_method: "equal",
    revision_no: 1,
    version: 1,
    created_by: { id: "u2", display_name: "Sana" },
    my_share: "1200.00",
    my_net: "-1200.00",
    created_at: "2026-12-17T10:00:00Z",
    updated_at: "2026-12-17T10:00:00Z",
    description: null,
    payers: [],
    splits: [],
    debts,
    has_completed_settlements: false,
    attachments: [],
    ...overrides,
  };
}

function settlement(status: string) {
  return {
    id: "s1",
    group_id: GROUP_ID,
    debt_id: "d1",
    expense_id: "e1",
    payer: { id: "me", display_name: "Arslan" },
    recipient: { id: "u2", display_name: "Sana" },
    recorded_by: "me",
    amount: { amount: "500.00", currency: "PKR" },
    method: "jazzcash",
    note: null,
    status,
    policy_applied: "recipient_confirmation",
    created_at: "2026-12-18T10:00:00Z",
    completed_at: null,
    responded_at: null,
    response_note: null,
  };
}

function wrap(children: ReactNode, ws: Workspace = workspace(), oversight = false, g: Group = group()) {
  return (
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: g, oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}>
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

/** The pending payments on a debt, as the form loads them for its default amount. */
function pendingOn(debtId: string, amounts: () => string[]) {
  return {
    [`GET ${API}/settlements?debt_id=${debtId}&status=pending&limit=100`]: () =>
      Response.json({
        data: amounts().map((amount) => ({
          ...settlement("pending"),
          debt_id: debtId,
          amount: { amount, currency: "PKR" },
        })),
        next_cursor: null,
      }),
  };
}

const people = {
  [`GET ${API}/groups/${GROUP_ID}/participants?limit=100`]: () => Response.json(PEOPLE),
  ...pendingOn("d1", () => []),
  ...pendingOn("d2", () => []),
};

describe("record a payment", () => {
  it("records a payment with the amount still owed, a method and one Idempotency-Key", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const keys: (string | null)[] = [];
    let attempt = 0;
    const calls = stubFetch({
      ...people,
      [`POST ${API}/settlements`]: (init) => {
        keys.push(new Headers(init.headers).get("Idempotency-Key"));
        attempt += 1;
        // The first try fails in transit; the retry must carry the same key.
        return attempt === 1
          ? Response.json({ code: "internal" }, { status: 503 })
          : Response.json(settlement("pending"), { status: 201 });
      },
    });
    const onRecorded = vi.fn();
    render(wrap(<RecordPayment expense={expense()} onRecorded={onRecorded} />));
    expect(await screen.findByText("You paying Sana (PKR 1,200.00 owed)")).toBeTruthy();
    const user = userEvent.setup();
    const amount = screen.getByLabelText("Amount (PKR)") as HTMLInputElement;
    expect(amount.value).toBe("1200.00");
    await user.clear(amount);
    await user.type(amount, "500");
    await user.selectOptions(screen.getByLabelText("How it was paid"), "jazzcash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(attempt).toBe(1));
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. It counts once Sana confirms it.")).toBeTruthy();
    expect(onRecorded).toHaveBeenCalledTimes(1);
    expect(keys[0]).toMatch(/^[0-9a-f]{32}$/);
    expect(keys[1]).toBe(keys[0]);
    expect(calls.filter((c) => c.key.startsWith("POST")).map((c) => c.body)).toEqual([
      { debt_id: "d1", amount: { amount: "500", currency: "PKR" }, method: "jazzcash" },
      { debt_id: "d1", amount: { amount: "500", currency: "PKR" }, method: "jazzcash" },
    ]);
    // The form is cleared for the next payment, which gets a new key.
    expect(amount.value).toBe("1200.00");
    await user.selectOptions(screen.getByLabelText("How it was paid"), "cash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(keys).toHaveLength(3));
    expect(keys[2]).not.toBe(keys[0]);
  });

  it("shows the payee's accounts to the person paying, each with a reveal", async () => {
    const calls = stubFetch({
      ...people,
      [`GET ${API}/users/u2/payment-accounts`]: () =>
        Response.json({
          items: [
            {
              id: "a1",
              user_id: "u2",
              provider: { id: "p1", code: "jazzcash", name: "JazzCash", kind: "wallet" },
              account_type: "mobile_wallet",
              account_title: "Sana Ali",
              masked_number: "•••• 4567",
              last4: "4567",
              has_iban: false,
              nickname: null,
              is_default: true,
              status: "active",
              version: 1,
              created_at: "2026-12-18T00:00:00Z",
              updated_at: "2026-12-18T00:00:00Z",
            },
          ],
        }),
      [`POST ${API}/users/u2/payment-accounts/a1/reveal`]: () =>
        Response.json({ id: "a1", account_number: "03001234567", iban: null }),
    });
    render(wrap(<RecordPayment expense={expense()} onRecorded={vi.fn()} />));
    const accounts = await screen.findByRole("region", { name: "Payment accounts of Sana" });
    expect(await within(accounts).findByText(/JazzCash •••• 4567/)).toBeTruthy();
    await userEvent.setup().click(within(accounts).getByRole("button", { name: "Show full number of JazzCash •••• 4567" }));
    expect(await within(accounts).findByText("03001234567")).toBeTruthy();
    expect(calls.map((c) => c.key)).toContain(`POST ${API}/users/u2/payment-accounts/a1/reveal`);
  });

  it("says when the payee has no account, and shows none to the one being paid", async () => {
    stubFetch({ ...people, [`GET ${API}/users/u2/payment-accounts`]: () => Response.json({ items: [] }) });
    render(wrap(<RecordPayment expense={expense()} onRecorded={vi.fn()} />));
    expect(await screen.findByText("Sana hasn't added a payment account yet.")).toBeTruthy();
    cleanup();
    const calls = stubFetch(people);
    render(wrap(<RecordPayment expense={expense([debt({ debtor_id: "u2", creditor_id: "me" })])} onRecorded={vi.fn()} />));
    expect(await screen.findByText("Sana paying you (PKR 1,200.00 owed)")).toBeTruthy();
    expect(screen.queryByRole("region", { name: /Payment accounts/ })).toBeNull();
    expect(calls.some((c) => c.key.includes("payment-accounts"))).toBe(false);
  });

  it("lets the creditor choose between their debts and sends the note", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      ...people,
      [`POST ${API}/settlements`]: () => Response.json(settlement("completed"), { status: 201 }),
    });
    const debts = [
      debt({ id: "d1", debtor_id: "u2", creditor_id: "me", outstanding: "1000.00" }),
      debt({ id: "d2", debtor_id: "u3", creditor_id: "me", outstanding: "800.00", status: "partially_settled" }),
    ];
    render(wrap(<RecordPayment expense={expense(debts)} onRecorded={vi.fn()} />));
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("Debt"), "d2");
    expect((screen.getByLabelText("Amount (PKR)") as HTMLInputElement).value).toBe("800.00");
    await user.selectOptions(screen.getByLabelText("How it was paid"), "cash");
    await user.type(screen.getByLabelText("Note (optional)"), "  Handed over at lunch ");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded.")).toBeTruthy();
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({
      debt_id: "d2",
      amount: { amount: "800.00", currency: "PKR" },
      method: "cash",
      note: "Handed over at lunch",
    });
  });

  it("starts a new key and reloads when the key was already used with other details", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const keys: (string | null)[] = [];
    const calls = stubFetch({
      ...people,
      [`POST ${API}/settlements`]: (init) => {
        keys.push(new Headers(init.headers).get("Idempotency-Key"));
        return keys.length === 1
          ? Response.json({ code: "idempotency_key_reused" }, { status: 409 })
          : Response.json(settlement("completed"), { status: 201 });
      },
    });
    const onRecorded = vi.fn();
    render(wrap(<RecordPayment expense={expense()} onRecorded={onRecorded} />));
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("How it was paid"), "cash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    expect(
      await screen.findByText("An earlier try was already recorded with other details. Check the payments first."),
    ).toBeTruthy();
    expect(onRecorded).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/^Payment recorded/)).toBeNull();
    await waitFor(() => expect(calls.filter((c) => c.key.includes("status=pending")).length).toBe(2));
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded.")).toBeTruthy();
    expect(keys).toHaveLength(2);
    expect(keys[1]).toMatch(/^[0-9a-f]{32}$/);
    expect(keys[1]).not.toBe(keys[0]);
  });

  it("keeps the key when the debt or amount changes after a failed try", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const keys: (string | null)[] = [];
    stubFetch({
      ...people,
      [`POST ${API}/settlements`]: (init) => {
        keys.push(new Headers(init.headers).get("Idempotency-Key"));
        return Response.json({ code: "internal" }, { status: 503 });
      },
    });
    const debts = [
      debt({ id: "d1", debtor_id: "u2", creditor_id: "me", outstanding: "1000.00" }),
      debt({ id: "d2", debtor_id: "u3", creditor_id: "me", outstanding: "800.00" }),
    ];
    const onRecorded = vi.fn();
    render(wrap(<RecordPayment expense={expense(debts)} onRecorded={onRecorded} />));
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("How it was paid"), "cash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(keys).toHaveLength(1));
    const amount = screen.getByLabelText("Amount (PKR)");
    await user.clear(amount);
    await user.type(amount, "300");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(keys).toHaveLength(2));
    await user.selectOptions(screen.getByLabelText("Debt"), "d2");
    await user.click(await screen.findByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(keys).toHaveLength(3));
    expect(new Set(keys).size).toBe(1);
    expect(onRecorded).not.toHaveBeenCalled();
  });

  it("defaults to what is owed less pending payments, and says when the rest is waiting", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let pending = ["500.00", "199.99"];
    const calls = stubFetch({
      ...people,
      ...pendingOn("d1", () => pending),
      [`POST ${API}/settlements`]: (init) => {
        pending = [...pending, JSON.parse(String(init.body)).amount.amount];
        return Response.json(settlement("pending"), { status: 201 });
      },
    });
    render(wrap(<RecordPayment expense={expense()} onRecorded={vi.fn()} />));
    await waitFor(() => expect((screen.getByLabelText("Amount (PKR)") as HTMLInputElement).value).toBe("500.01"));
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("How it was paid"), "cash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. It counts once Sana confirms it.")).toBeTruthy();
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toMatchObject({ amount: { amount: "500.01" } });
    // The pending list is loaded again, and now covers all that is owed.
    expect(await screen.findByText("The rest of this debt is waiting for confirmation.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
    expect(screen.queryByLabelText("Amount (PKR)")).toBeNull();
  });

  it("works in whole yen for a JPY debt", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      [`GET ${API}/groups/${GROUP_ID}/participants?limit=100`]: () => Response.json(PEOPLE),
      [`GET ${API}/settlements?debt_id=d1&status=pending&limit=100`]: () =>
        Response.json({
          data: [{ ...settlement("pending"), amount: { amount: "500", currency: "JPY" } }],
          next_cursor: null,
        }),
      [`POST ${API}/settlements`]: () => Response.json(settlement("pending"), { status: 201 }),
    });
    const jpy = expense([debt({ original: "1200", outstanding: "1200" })], {
      amount: { amount: "3000", currency: "JPY" },
    });
    render(wrap(<RecordPayment expense={jpy} onRecorded={vi.fn()} />));
    const amount = (await screen.findByLabelText("Amount (JPY)")) as HTMLInputElement;
    await waitFor(() => expect(amount.value).toBe("700"));
    expect(amount.validity.patternMismatch).toBe(false);
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("How it was paid"), "cash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("POST"))).toBe(true));
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toMatchObject({ amount: { amount: "700", currency: "JPY" } });
    await user.clear(amount);
    await user.type(amount, "700.50");
    expect(amount.validity.patternMismatch).toBe(true);
  });

  it("sends nothing when the confirmation is dismissed", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    const calls = stubFetch(people);
    render(wrap(<RecordPayment expense={expense()} onRecorded={vi.fn()} />));
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("How it was paid"), "cash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });

  it("lets a Viewer pay their own debt, and tells them to ask where", async () => {
    stubFetch({ ...people });
    render(wrap(<RecordPayment expense={expense()} onRecorded={vi.fn()} />, workspace({ role: "viewer" })));
    expect(await screen.findByRole("button", { name: "Record payment" })).toBeTruthy();
    expect(screen.getByText(/Viewers can't see payment accounts/)).toBeTruthy();
  });

  it("offers nothing through oversight, in an archived group, or on others' or settled debts", async () => {
    const cases: [Expense, Workspace, boolean, Group][] = [
      [expense(), workspace({ role: "admin" }), true, group()],
      [expense(), workspace(), false, group({ status: "archived" })],
      [expense([debt({ debtor_id: "u3", creditor_id: "u2" })]), workspace(), false, group()],
      [expense([debt({ status: "settled", outstanding: "0.00" })]), workspace(), false, group()],
      [expense([debt()], { status: "reversed" }), workspace(), false, group()],
    ];
    for (const [data, ws, oversight, g] of cases) {
      stubFetch({ ...people, [`GET ${API}/groups/${GROUP_ID}/participants?oversight=true&limit=100`]: () => Response.json(PEOPLE) });
      const { container } = render(wrap(<RecordPayment expense={data} onRecorded={vi.fn()} />, ws, oversight, g));
      expect(container.innerHTML).toBe("");
      cleanup();
    }
  });
});

describe("proof after recording", () => {
  it("offers Add proof for the new payment and attaches it", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const FILE = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
    let attached = false;
    const proofFile = { file_id: FILE, content_type: "image/png", size_bytes: 4, attached_by: "me", attached_at: "2026-12-18T11:00:00Z" };
    const calls = stubFetch({
      ...people,
      [`POST ${API}/settlements`]: () => Response.json(settlement("pending"), { status: 201 }),
      [`GET ${API}/settlements/s1`]: () =>
        Response.json({ ...settlement("pending"), attachments: attached ? [proofFile] : [] }),
      [`POST ${API}/settlements/s1/attachments`]: () => {
        attached = true;
        return Response.json(proofFile, { status: 201 });
      },
    });
    const inner = globalThis.fetch;
    const uploads: FormData[] = [];
    globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
      if (String(input) === "/api/files/upload") {
        uploads.push(init.body as FormData);
        return Response.json({ file_id: FILE }, { status: 201 });
      }
      return inner(input, init);
    }) as typeof fetch;
    render(wrap(<RecordPayment expense={expense()} onRecorded={vi.fn()} />));
    const user = userEvent.setup();
    await screen.findByText("You paying Sana (PKR 1,200.00 owed)");
    // No proof offer before a payment is recorded.
    expect(screen.queryByRole("button", { name: "Add proof" })).toBeNull();
    await user.selectOptions(screen.getByLabelText("How it was paid"), "jazzcash");
    await user.click(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. It counts once Sana confirms it.")).toBeTruthy();
    await screen.findByRole("button", { name: "Add proof" });
    await user.upload(screen.getByTestId("receipt-input"), new File([new Uint8Array([0x89])], "p.png", { type: "image/png" }));
    expect(await screen.findByRole("img", { name: "Proof 1" })).toBeTruthy();
    expect(uploads[0].get("purpose")).toBe("settlement_proof");
    expect(calls.find((c) => c.key === `POST ${API}/settlements/s1/attachments`)?.body).toEqual({ file_id: FILE });
  });
});
