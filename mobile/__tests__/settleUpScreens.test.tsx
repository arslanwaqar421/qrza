import { router } from "expo-router";
import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import type { DebtDetail, DebtView, MyBalances } from "../src/api/debts";
import { ApiError, NetworkError } from "../src/api/errors";
import type { Expense } from "../src/api/expenses";
import type { Group } from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import type { Settlement } from "../src/api/settlements";
import type { Role, Workspace } from "../src/api/workspaces";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: null,
    last_active_workspace_id: null,
  },
};
const mockSession = {
  getState: () => mockState,
  subscribe: () => () => {},
  onSignOut: () => () => {},
  restore: jest.fn(async () => {}),
  refreshUser: jest.fn(async () => {}),
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
// A getter, because the API modules import the session before this file's consts run.
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

const KEY = /^[A-Za-z0-9_-]{32,128}$/;

function workspaceAs(role: Role): Workspace {
  return {
    id: "w1",
    type: "organization",
    name: "Flat 4B",
    description: null,
    base_currency: "PKR",
    settlement_policy: "recipient_confirmation",
    status: "active",
    archived_at: null,
    version: 1,
    created_at: "2026-12-18T00:00:00Z",
    updated_at: "2026-12-18T00:00:00Z",
    role,
    currency_locked: false,
  };
}

function groupOf(id: string, name: string, status: Group["status"] = "active"): Group {
  return {
    id,
    name,
    description: null,
    status,
    created_by: "u1",
    archived_at: null,
    version: 1,
    created_at: "2026-12-18T00:00:00Z",
    updated_at: "2026-12-18T00:00:00Z",
    is_manager: false,
  };
}

const people = {
  u1: { id: "u1", display_name: "Ayesha" },
  u3: { id: "u3", display_name: "Sana" },
  u4: { id: "u4", display_name: "Bilal" },
};

function debtOf(
  id: string,
  debtor: keyof typeof people,
  creditor: keyof typeof people,
  outstanding: string,
  extra: Partial<DebtView> = {},
): DebtView {
  return {
    id,
    group_id: "g1",
    expense_id: "e1",
    expense_title: "Dinner",
    debtor: people[debtor],
    creditor: people[creditor],
    original: { amount: outstanding, currency: "PKR" },
    current: { amount: outstanding, currency: "PKR" },
    outstanding: { amount: outstanding, currency: "PKR" },
    status: "open",
    created_at: "2026-12-18T00:00:00Z",
    settled_at: null,
    ...extra,
  };
}

const debts: DebtView[] = [
  debtOf("d1", "u3", "u1", "500.00"),
  debtOf("d2", "u3", "u1", "0.00", { status: "settled", expense_title: "Old taxi" }),
  debtOf("d3", "u1", "u4", "100.00", {
    group_id: "g2",
    expense_title: "Jeep",
    status: "partially_settled",
  }),
  debtOf("d4", "u3", "u1", "250.00", {
    group_id: "g2",
    expense_title: null,
    created_at: "2026-12-17T00:00:00Z",
  }),
];

const balances: MyBalances = {
  currency: "PKR",
  owed_to_me: "750.00",
  i_owe: "100.00",
  net: "650.00",
  people: [
    { person: people.u3, net: "750.00" },
    { person: people.u4, net: "-100.00" },
  ],
};

function settlementOf(id: string, extra: Partial<Settlement> = {}): Settlement {
  return {
    id,
    group_id: "g1",
    debt_id: "d1",
    expense_id: "e1",
    payer: people.u3,
    recipient: people.u1,
    recorded_by: "u3",
    amount: { amount: "300.00", currency: "PKR" },
    method: "jazzcash",
    note: "Sent from my phone",
    status: "pending",
    policy_applied: "recipient_confirmation",
    created_at: "2026-12-18T10:00:00Z",
    completed_at: null,
    responded_at: null,
    response_note: null,
    ...extra,
  };
}

const pendingFromSana = settlementOf("s1");
const pendingToBilal = settlementOf("s2", {
  group_id: "g2",
  debt_id: "d3",
  payer: people.u1,
  recipient: people.u4,
  recorded_by: "u1",
  amount: { amount: "50.00", currency: "PKR" },
  method: "cash",
  note: null,
});

type Setup = {
  role?: Role;
  pending?: Settlement[];
  debt?: DebtDetail;
  /** Ids of groups that are archived. */
  archived?: string[];
  extra?: Handler;
};

function serve({
  role = "member",
  pending = [pendingFromSana, pendingToBilal],
  debt = { ...debts[0], entries: [], settlements: [] },
  archived = [],
  extra,
}: Setup = {}) {
  let waiting = pending;
  const group = (id: string, name: string) =>
    groupOf(id, name, archived.includes(id) ? "archived" : "active");
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    const move = /^\/workspaces\/w1\/settlements\/([^/]+)\/(confirm|reject|cancel)$/.exec(path);
    if (move && options.method === "POST") {
      const found = waiting.find((item) => item.id === move[1]);
      waiting = waiting.filter((item) => item.id !== move[1]);
      const status = { confirm: "completed", reject: "rejected", cancel: "cancelled" }[
        move[2] as "confirm"
      ] as Settlement["status"];
      return { ...found, status };
    }
    if (path === "/workspaces/w1/settlements" && options.method === "POST") {
      const body = options.body as { amount: Settlement["amount"]; method: Settlement["method"] };
      return settlementOf("s9", {
        payer: people.u3,
        recipient: people.u1,
        recorded_by: "u1",
        amount: body.amount,
        method: body.method,
        status: "completed",
      });
    }
    if (!options.method) {
      if (path === "/workspaces/w1") return workspaceAs(role);
      if (path === "/workspaces/w1/balances/me") return balances;
      if (path === "/workspaces/w1/debts") {
        const status = options.query?.status;
        return {
          data: status === undefined ? debts : debts.filter((item) => item.status === status),
          next_cursor: null,
        };
      }
      if (path === "/workspaces/w1/debts/d1") return debt;
      if (path === "/workspaces/w1/groups") {
        return { data: [group("g1", "Hunza trip"), group("g2", "Flat")], next_cursor: null };
      }
      if (path === "/workspaces/w1/groups/g1") return group("g1", "Hunza trip");
      if (path === "/workspaces/w1/groups/g1/participants") {
        return {
          data: [
            {
              user_id: "u1",
              display_name: "Ayesha",
              role: "member",
              status: "active",
              joined_at: "2026-12-18T00:00:00Z",
            },
            {
              user_id: "u3",
              display_name: "Sana",
              role: "member",
              status: "active",
              joined_at: "2026-12-18T00:00:00Z",
            },
          ],
          next_cursor: null,
        };
      }
      if (path === "/workspaces/w1/groups/g1/balances") return { currency: "PKR", items: [] };
      if (path === "/workspaces/w1/groups/g1/expenses") return { data: [], next_cursor: null };
      if (path === "/workspaces/w1/settlements") {
        if (options.query?.status === "pending") {
          return { data: waiting, next_cursor: null };
        }
        return {
          data: [
            settlementOf("s5", { status: "completed", method: "bank_transfer" }),
            settlementOf("s6", {
              payer: people.u1,
              recipient: people.u3,
              recorded_by: "u1",
              status: "rejected",
              method: "cash",
            }),
            settlementOf("s7", { group_id: "g2" }),
          ],
          next_cursor: null,
        };
      }
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

const callsTo = (path: string, method?: string) =>
  mockSession.authorized.mock.calls.filter(
    (call) => call[0] === path && (call[1] as RequestOptions | undefined)?.method === method,
  );

async function pressAlertButton(alert: jest.SpyInstance, text: string, index = 0) {
  const buttons = alert.mock.calls[index][2] as AlertButton[];
  await act(async () => {
    await buttons.find((button) => button.text === text)?.onPress?.();
  });
}

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

const settleUrl = "/workspaces/w1/settle";
const payUrl = "/workspaces/w1/settle/pay/d1";

describe("settle up", () => {
  it("shows who owes whom, and the open debts with someone by group", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: settleUrl });
    expect(await screen.findByText("Owes you PKR 750.00")).toBeTruthy();
    expect(screen.getByText("You owe PKR 100.00")).toBeTruthy();
    expect(screen.getByText("PKR 750.00")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: /^Sana, Owes you/ }));
    expect(await screen.findByText("With Sana")).toBeTruthy();
    expect(screen.getByText("Hunza trip")).toBeTruthy();
    expect(screen.getByText("Flat")).toBeTruthy();
    expect(screen.getByText("Dinner")).toBeTruthy();
    // An expense without a title, and no settled debt.
    expect(screen.getByText("Expense")).toBeTruthy();
    expect(screen.queryByText("Old taxi")).toBeNull();
    expect(screen.getAllByText("Sana owes you")).toHaveLength(2);
    expect(screen.queryByText("Jeep")).toBeNull();
    const pay = screen.getAllByRole("button", { name: "Record only this one" });
    expect(pay).toHaveLength(2);
    await fireEvent.press(pay[0]);
    await waitFor(() => expect(screen).toHavePathname(payUrl));
  });

  it("opens a debt with its history from the list", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: /^Sana, Owes you/ }));
    await fireEvent.press(await screen.findByRole("button", { name: /^Dinner, Sana owes you/ }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/debts/d1"));
  });

  it("says when everyone is settled up", async () => {
    serve({
      pending: [],
      extra: (path) =>
        path === "/workspaces/w1/balances/me"
          ? { ...balances, owed_to_me: "0.00", i_owe: "0.00", net: "0.00", people: [] }
          : undefined,
    });
    await renderRouter("src/app", { initialUrl: settleUrl });
    expect(
      await screen.findByText("You're settled up: nobody owes you and you don't owe anyone."),
    ).toBeTruthy();
    expect(screen.queryByText("Waiting for you")).toBeNull();
  });

  it("keeps to one group when opened from it, with nets from its debts", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: `${settleUrl}?groupId=g1` });
    expect(await screen.findByText("In Hunza trip")).toBeTruthy();
    expect(await screen.findByText("Owes you PKR 500.00")).toBeTruthy();
    expect(screen.queryByText("You owe PKR 100.00")).toBeNull();
    expect(callsTo("/workspaces/w1/balances/me")).toHaveLength(0);
    // Only debts that can still be paid are read, not the whole history.
    for (const status of ["open", "partially_settled"]) {
      expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/debts", {
        query: { group_id: "g1", status, limit: 100 },
        signal: expect.any(AbortSignal),
      });
    }
    expect(callsTo("/workspaces/w1/debts")).toHaveLength(2);
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/settlements", {
      query: { status: "pending", group_id: "g1", limit: 100 },
      signal: expect.any(AbortSignal),
    });
    // The payment to Bilal is in another group.
    expect(await screen.findByText("Sana paid you")).toBeTruthy();
    expect(screen.queryByText("You paid Bilal")).toBeNull();
  });

  it("keeps the rest shown when pending payments fail to load", async () => {
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && options.query?.status === "pending") {
          throw new ApiError(503, "service_unavailable", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: settleUrl });
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(await screen.findByText("Owes you PKR 750.00")).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
  });
});

describe("payments waiting for an answer", () => {
  it("lists payments waiting for me and for them", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: settleUrl });
    expect(await screen.findByText("Waiting for you")).toBeTruthy();
    expect(screen.getByText("Sana paid you")).toBeTruthy();
    expect(screen.getByText(/^JazzCash · .* · Sent from my phone$/)).toBeTruthy();
    expect(screen.getByText("PKR 300.00")).toBeTruthy();
    expect(screen.getByText("Waiting for them")).toBeTruthy();
    expect(screen.getByText("You paid Bilal")).toBeTruthy();
    expect(screen.getByText(/^Waiting for Bilal to confirm · Cash · /)).toBeTruthy();
  });

  it("confirms after asking, then reloads", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Confirm" }));
    expect(alert).toHaveBeenCalledTimes(1);
    expect(alert.mock.calls[0][1]).toContain("Sana says they paid you PKR 300.00");
    const reads = callsTo("/workspaces/w1/settlements").length;
    await pressAlertButton(alert, "Confirm");
    expect(callsTo("/workspaces/w1/settlements/s1/confirm", "POST")).toHaveLength(1);
    await waitFor(() => expect(screen.queryByText("Sana paid you")).toBeNull());
    expect(callsTo("/workspaces/w1/settlements").length).toBeGreaterThan(reads);
  });

  it("sends nothing when the confirmation is declined", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Confirm" }));
    await pressAlertButton(alert, "Not yet");
    expect(callsTo("/workspaces/w1/settlements/s1/confirm", "POST")).toHaveLength(0);
    expect(screen.getByText("Sana paid you")).toBeTruthy();
  });

  it("rejects with an optional note, after asking", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reject" }));
    await fireEvent.changeText(
      screen.getByLabelText("Why reject it? (optional)"),
      "  Not in my account\r\n",
    );
    await fireEvent.press(screen.getByRole("button", { name: "Reject payment" }));
    await pressAlertButton(alert, "Reject");
    expect(mockSession.authorized).toHaveBeenCalledWith(
      "/workspaces/w1/settlements/s1/reject",
      { method: "POST", body: { note: "Not in my account" } },
    );
    await waitFor(() => expect(screen.queryByText("Sana paid you")).toBeNull());
  });

  it("rejects without a note, and refuses a note with hidden characters", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Reject" }));
    await fireEvent.changeText(screen.getByLabelText("Why reject it? (optional)"), "a\u202Eb");
    await fireEvent.press(screen.getByRole("button", { name: "Reject payment" }));
    expect(screen.getByText("Remove hidden or control characters.")).toBeTruthy();
    expect(alert).not.toHaveBeenCalled();
    await fireEvent.changeText(screen.getByLabelText("Why reject it? (optional)"), "  ");
    await fireEvent.press(screen.getByRole("button", { name: "Reject payment" }));
    await pressAlertButton(alert, "Reject");
    expect(mockSession.authorized).toHaveBeenCalledWith(
      "/workspaces/w1/settlements/s1/reject",
      { method: "POST", body: {} },
    );
  });

  it("cancels my own pending payment after asking", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Cancel payment" }));
    expect(alert.mock.calls[0][1]).toContain("Your payment of PKR 50.00 to Bilal");
    await pressAlertButton(alert, "Cancel payment");
    expect(callsTo("/workspaces/w1/settlements/s2/cancel", "POST")).toHaveLength(1);
    await waitFor(() => expect(screen.queryByText("You paid Bilal")).toBeNull());
  });

  it("opens one confirmation when pressed twice", async () => {
    serve();
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    const confirm = await screen.findByRole("button", { name: "Confirm" });
    await fireEvent.press(confirm);
    await fireEvent.press(confirm);
    expect(alert).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["settlement_not_pending", 409, "This payment has already been answered or cancelled."],
    [
      "not_settlement_recipient",
      403,
      "Only the person receiving the money can confirm or reject this payment.",
    ],
    [
      "settlement_exceeds_outstanding",
      409,
      "The debt has gone down since this was recorded. Reject it and ask them to record it again.",
    ],
    ["group_archived", 409, "This group is archived, so it can't be changed."],
  ] as const)("explains a %s refusal and reloads", async (code, status, message) => {
    serve({
      extra: (path) => {
        if (path.endsWith("/confirm")) throw new ApiError(status, code, "server words");
        return undefined;
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Confirm" }));
    const reads = callsTo("/workspaces/w1/settlements").length;
    await pressAlertButton(alert, "Confirm");
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    await waitFor(() => expect(callsTo("/workspaces/w1/settlements").length).toBe(reads + 1));
  });

  it("explains a cancel refused because someone else recorded it", async () => {
    serve({
      extra: (path) => {
        if (path.endsWith("/cancel")) {
          throw new ApiError(403, "not_settlement_payer", "server words");
        }
        return undefined;
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Cancel payment" }));
    await pressAlertButton(alert, "Cancel payment");
    expect(
      await screen.findByText("Only the person who recorded this payment can cancel it."),
    ).toBeTruthy();
  });

  it("lets a Viewer answer payments and record them", async () => {
    serve({ role: "viewer" });
    await renderRouter("src/app", { initialUrl: settleUrl });
    expect(await screen.findByText("Sana paid you")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Confirm" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel payment" })).toBeTruthy();
    await fireEvent.press(await screen.findByRole("button", { name: /^Bilal, You owe/ }));
    expect(await screen.findByRole("button", { name: "Record payment" })).toBeTruthy();
  });

  it("shows payments made together as one, and rejects them together", async () => {
    const sent: unknown[] = [];
    serve({
      pending: [
        pendingFromSana,
        settlementOf("s3", { debt_id: "d4", amount: { amount: "20.50", currency: "PKR" } }),
      ],
      extra: (path, options) => {
        if (path !== "/workspaces/w1/settlements/batch/reject") return undefined;
        sent.push(options.body);
        return { data: [] };
      },
    });
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: settleUrl });
    expect(await screen.findAllByText("Sana paid you")).toHaveLength(1);
    expect(screen.getByText("PKR 320.50")).toBeTruthy();
    expect(screen.getByText(/^2 bills · JazzCash · /)).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Reject" }));
    await fireEvent.changeText(screen.getByLabelText("Why reject it? (optional)"), "Not yet");
    await fireEvent.press(screen.getByRole("button", { name: "Reject payment" }));
    await pressAlertButton(alert, "Reject");
    expect(sent).toEqual([{ settlement_ids: ["s1", "s3"], note: "Not yet" }]);
  });
});

describe("paying one person in one go", () => {
  const personUrl = "/workspaces/w1/settle/person/u3";

  function serveBatch(setup: Setup = {}) {
    const sent: { body: unknown; key: unknown }[] = [];
    serve({
      pending: [],
      ...setup,
      extra: (path, options) => {
        const answer = setup.extra?.(path, options);
        if (answer !== undefined) return answer;
        if (path !== "/workspaces/w1/settlements/batch") return undefined;
        sent.push({ body: options.body, key: options.idempotencyKey });
        const both = { recorded_by: "u1", status: "completed" as const };
        return { data: [settlementOf("s8", both), settlementOf("s9", both)] };
      },
    });
    return sent;
  }

  it("is offered once there is more than one bill with someone", async () => {
    serveBatch();
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: /^Bilal, You owe/ }));
    expect(await screen.findByRole("button", { name: "Record payment" })).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: /^Sana, Owes you/ }));
    expect(await screen.findAllByRole("button", { name: "Record only this one" })).toHaveLength(2);
    await fireEvent.press(screen.getByRole("button", { name: "Record money from Sana" }));
    await waitFor(() => expect(screen).toHavePathname(personUrl));
  });

  it("records everything by default, the oldest bill first", async () => {
    const sent = serveBatch();
    await renderRouter("src/app", { initialUrl: personUrl });
    expect(await screen.findByText("Sana pays you")).toBeTruthy();
    expect(screen.getByText("2 bills")).toBeTruthy();
    expect(screen.getByLabelText("Amount (PKR)").props.value).toBe("750.00");
    expect(screen.getByText("Pays every bill:")).toBeTruthy();
    await fireEvent.press(screen.getByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. The debts have gone down.")).toBeTruthy();
    expect(screen.getByText("PKR 750.00")).toBeTruthy();
    expect(sent).toEqual([
      {
        body: {
          items: [
            { debt_id: "d4", amount: { amount: "250.00", currency: "PKR" } },
            { debt_id: "d1", amount: { amount: "500.00", currency: "PKR" } },
          ],
          method: "cash",
          note: null,
        },
        key: expect.stringMatching(KEY),
      },
    ]);
  });

  it("says which bills a smaller amount pays, less what already waits", async () => {
    const sent = serveBatch({ pending: [settlementOf("s1", { debt_id: "d4", amount: { amount: "50.00", currency: "PKR" } })] });
    await renderRouter("src/app", { initialUrl: personUrl });
    const amount = await screen.findByLabelText("Amount (PKR)");
    expect(amount.props.value).toBe("700.00");
    expect(screen.getByText("PKR 50.00 more is waiting for you to confirm")).toBeTruthy();
    await fireEvent.changeText(amount, "210");
    expect(screen.getByText("Pays the oldest bills first:")).toBeTruthy();
    expect(screen.getByText(/of PKR 500.00/)).toBeTruthy();
    await fireEvent.press(screen.getByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].body).toMatchObject({
      items: [
        { debt_id: "d4", amount: { amount: "200.00" } },
        { debt_id: "d1", amount: { amount: "10.00" } },
      ],
    });
  });

  it("keeps money owed the other way apart, and switches to it", async () => {
    const back = debtOf("d5", "u1", "u3", "40.00", { expense_title: "Tea" });
    serveBatch({
      role: "viewer",
      extra: (path, options) =>
        path === "/workspaces/w1/debts"
          ? { data: [...debts, back].filter((d) => d.status === options.query?.status), next_cursor: null }
          : undefined,
    });
    await renderRouter("src/app", { initialUrl: personUrl });
    expect(
      await screen.findByText("You also owe Sana PKR 40.00. Record that separately."),
    ).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Pay Sana" }));
    expect(await screen.findByText("You pay Sana")).toBeTruthy();
    expect(screen.getByLabelText("Amount (PKR)").props.value).toBe("40.00");
    // A Viewer may pay, but the API shows them no account numbers.
    expect(
      screen.getByText("Ask Sana where to send the money: Viewers can't see payment accounts."),
    ).toBeTruthy();
  });

  it("leaves bills in an archived group out", async () => {
    serveBatch({ archived: ["g1", "g2"] });
    await renderRouter("src/app", { initialUrl: personUrl });
    expect(await screen.findByText("Nothing is left to pay between you two.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
  });
});

describe("archived groups and screen readers", () => {
  it("offers no answers, cancels or payments in an archived group", async () => {
    // Sana's payment is in g1, the payment to Bilal and the Flat debt in g2.
    serve({ archived: ["g2"] });
    await renderRouter("src/app", { initialUrl: settleUrl });
    expect(await screen.findByText("You paid Bilal")).toBeTruthy();
    expect(
      await screen.findByText("This group is archived, so payments can't be cancelled."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel payment" })).toBeNull();
    // Still offered in the active group.
    expect(screen.getByRole("button", { name: "Confirm" })).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: /^Sana, Owes you/ }));
    expect(await screen.findByText("With Sana")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Record payment" })).toHaveLength(1);
    expect(screen.getByText("This group is archived, so payments can't be recorded.")).toBeTruthy();
  });

  it("hides Confirm and Reject for a payment in an archived group", async () => {
    serve({ archived: ["g1"] });
    await renderRouter("src/app", { initialUrl: `${settleUrl}?groupId=g1` });
    expect(
      await screen.findByText("This group is archived, so payments can't be answered."),
    ).toBeTruthy();
    expect(screen.getByText("Archived: read only")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("says whether a person's debts are shown", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: settleUrl });
    const sana = await screen.findByRole("button", { name: /^Sana, Owes you/ });
    expect(sana.props.accessibilityState).toMatchObject({ expanded: false });
    await fireEvent.press(sana);
    expect(await screen.findByText("With Sana")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: /^Sana, Owes you/ }).props.accessibilityState,
    ).toMatchObject({ expanded: true });
  });

  it("reads a group's payment as who paid whom", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("tab", { name: "Payments" }));
    expect(
      await screen.findByLabelText("You paid Sana, PKR 300.00, Rejected"),
    ).toBeTruthy();
    expect(screen.getByLabelText("Sana paid you, PKR 300.00, Completed")).toBeTruthy();
    await fireEvent.press(screen.getByLabelText("Sana paid you, PKR 300.00, Completed"));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/payments/s5"));
  });
});

describe("recording a payment", () => {
  const recordCalls = () => callsTo("/workspaces/w1/settlements", "POST");

  /** Leave the payment screen for Settle up, then open it again as a new screen. */
  async function reopenPayment() {
    await act(async () => router.replace(settleUrl));
    await waitFor(() => expect(screen).toHavePathname(settleUrl));
    await act(async () => router.push(payUrl));
    await waitFor(() => expect(screen).toHavePathname(payUrl));
  }

  it("records the whole amount by default, with a key, and says it completed", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: settleUrl });
    await fireEvent.press(await screen.findByRole("button", { name: /^Sana, Owes you/ }));
    await fireEvent.press((await screen.findAllByRole("button", { name: "Record only this one" }))[0]);
    expect(await screen.findByText("Sana pays you")).toBeTruthy();
    expect(screen.getByLabelText("Amount (PKR)").props.value).toBe("500.00");
    await fireEvent.press(screen.getByRole("radio", { name: "JazzCash" }));
    await fireEvent.changeText(screen.getByLabelText("Note (optional)"), " Got it ");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(recordCalls()).toHaveLength(1);
    const [, options] = recordCalls()[0] as [string, RequestOptions];
    expect(options.body).toEqual({
      debt_id: "d1",
      amount: { amount: "500.00", currency: "PKR" },
      method: "jazzcash",
      note: "Got it",
    });
    expect(options.idempotencyKey).toMatch(KEY);
    expect(
      await screen.findByText("Payment recorded. The debt has gone down."),
    ).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen).toHavePathname(settleUrl));
  });

  it("offers Add proof after recording, which replaces the form with the payment", async () => {
    serve({
      extra: (path, options) =>
        path === "/workspaces/w1/settlements/s9" && !options.method
          ? { ...settlementOf("s9", { status: "completed" }), history: [], attachments: [] }
          : undefined,
    });
    await renderRouter("src/app", { initialUrl: settleUrl });
    await act(async () => router.push(payUrl));
    await fireEvent.press(await screen.findByRole("radio", { name: "JazzCash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByRole("button", { name: "Done" })).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Add proof" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/payments/s9"));
    await act(async () => router.back());
    await waitFor(() => expect(screen).toHavePathname(settleUrl));
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
  });

  it("shows the payee's accounts to the one paying, with a reveal", async () => {
    const accounts = "/workspaces/w1/users/u3/payment-accounts";
    serve({
      debt: { ...debtOf("d1", "u1", "u3", "500.00"), entries: [], settlements: [] },
      extra: (path, options) => {
        if (path === accounts && !options.method) {
          return {
            items: [
              {
                id: "a1",
                user_id: "u3",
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
          };
        }
        if (path === `${accounts}/a1/reveal` && options.method === "POST") {
          return { id: "a1", account_number: "03001234567", iban: null };
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    expect(await screen.findByText("Where to pay Sana")).toBeTruthy();
    expect(await screen.findByText("JazzCash •••• 4567 · Default")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Show full number of JazzCash •••• 4567" }));
    expect(await screen.findByText("03001234567")).toBeTruthy();
    expect(screen.queryByText("IBAN")).toBeNull();
    expect(callsTo(`${accounts}/a1/reveal`, "POST")).toHaveLength(1);
  });

  it("says when the payee has no account", async () => {
    serve({
      debt: { ...debtOf("d1", "u1", "u3", "500.00"), entries: [], settlements: [] },
      extra: (path) => (path === "/workspaces/w1/users/u3/payment-accounts" ? { items: [] } : undefined),
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    expect(await screen.findByText("Sana hasn't added a payment account yet.")).toBeTruthy();
  });

  it("shows no accounts to the one being paid", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: payUrl });
    expect(await screen.findByText("Sana pays you")).toBeTruthy();
    expect(screen.queryByText(/Where to pay/)).toBeNull();
    expect(mockSession.authorized.mock.calls.some(([path]) => String(path).includes("payment-accounts"))).toBe(
      false,
    );
  });

  it("says when the payment waits for the other person", async () => {
    serve({
      debt: { ...debtOf("d1", "u1", "u3", "500.00"), entries: [], settlements: [] },
      extra: (path, options) =>
        path === "/workspaces/w1/settlements" && options.method === "POST"
          ? settlementOf("s9", {
              payer: people.u1,
              recipient: people.u3,
              recorded_by: "u1",
              status: "pending",
            })
          : undefined,
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    expect(await screen.findByText("You pay Sana")).toBeTruthy();
    expect(
      screen.getByText("Sana will be asked to confirm it before the debt goes down."),
    ).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "۲۰۰");
    await fireEvent.press(screen.getByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect((recordCalls()[0][1] as RequestOptions).body).toMatchObject({
      amount: { amount: "200.00", currency: "PKR" },
      method: "cash",
      note: null,
    });
    expect(
      await screen.findByText("Payment recorded. It's waiting for Sana to confirm it."),
    ).toBeTruthy();
  });

  it("checks the amount and method before sending anything", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: payUrl });
    const amount = await screen.findByLabelText("Amount (PKR)");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(screen.getByText("Pick how it was paid.")).toBeTruthy();
    await fireEvent.press(screen.getByRole("radio", { name: "Cash" }));
    await fireEvent.changeText(amount, "500.01");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(screen.getByText("That's more than the PKR 500.00 left to pay.")).toBeTruthy();
    await fireEvent.changeText(amount, "0");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(screen.getByText("Enter an amount above zero.")).toBeTruthy();
    await fireEvent.changeText(amount, "10.123");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(screen.getByText("Use at most 2 decimal places.")).toBeTruthy();
    expect(recordCalls()).toHaveLength(0);
  });

  it("counts payments waiting to be confirmed against what can be paid", async () => {
    serve({
      debt: {
        ...debts[0],
        entries: [],
        settlements: [
          {
            id: "s1",
            amount: "300.00",
            method: "jazzcash",
            status: "pending",
            created_at: "2026-12-18T10:00:00Z",
          },
        ],
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    expect(await screen.findByText("Left to pay")).toBeTruthy();
    expect(screen.getByLabelText("Amount (PKR)").props.value).toBe("200.00");
  });

  it("records one payment when pressed twice quickly, with one key", async () => {
    let release: (value: unknown) => void = () => {};
    serve({
      extra: (path, options) =>
        path === "/workspaces/w1/settlements" && options.method === "POST"
          ? new Promise((resolve) => {
              release = resolve;
            })
          : undefined,
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    const save = screen.getByRole("button", { name: "Record payment" });
    await act(async () => {
      void fireEvent.press(save);
      void fireEvent.press(save);
      release(settlementOf("s9", { status: "completed" }));
    });
    expect(recordCalls()).toHaveLength(1);
    expect(
      await screen.findByText("Payment recorded. The debt has gone down."),
    ).toBeTruthy();
  });

  it("keeps one key for every try on the screen, edits included", async () => {
    let failures = 2;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && options.method === "POST" && failures > 0) {
          failures -= 1;
          throw new ApiError(503, "service_unavailable", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "400");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. The debt has gone down.")).toBeTruthy();
    const keys = recordCalls().map((call) => (call[1] as RequestOptions).idempotencyKey);
    expect(keys).toHaveLength(3);
    expect(new Set(keys).size).toBe(1);
    expect(keys[0]).toMatch(KEY);
  });

  it("sends an edit after a lost reply with the same key", async () => {
    let lost = true;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && options.method === "POST" && lost) {
          lost = false;
          throw new NetworkError();
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(
      await screen.findByText("Can't reach QRZA. Check your connection and try again."),
    ).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "450");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. The debt has gone down.")).toBeTruthy();
    const calls = recordCalls().map((call) => call[1] as RequestOptions);
    expect(calls).toHaveLength(2);
    expect(calls[1].idempotencyKey).toBe(calls[0].idempotencyKey);
    expect(calls[1].body).toMatchObject({ amount: { amount: "450.00", currency: "PKR" } });
  });

  it("keeps an unanswered key when the screen is left and opened again", async () => {
    let lost = true;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && options.method === "POST" && lost) {
          // Maybe saved on the server, but the reply never arrived.
          lost = false;
          throw new NetworkError("timeout");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "200");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(
      await screen.findByText("Can't reach QRZA. Check your connection and try again."),
    ).toBeTruthy();
    await reopenPayment();
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "200");
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. The debt has gone down.")).toBeTruthy();

    // Once saved, the next payment on this debt gets a key of its own.
    await reopenPayment();
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. The debt has gone down.")).toBeTruthy();
    const keys = recordCalls().map((call) => (call[1] as RequestOptions).idempotencyKey);
    expect(keys).toHaveLength(3);
    expect(keys[0]).toMatch(KEY);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).toMatch(KEY);
    expect(keys[2]).not.toBe(keys[0]);
  });

  it("drops a key refused with a 4xx, so the screen opened again starts afresh", async () => {
    let refuse = true;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && options.method === "POST" && refuse) {
          refuse = false;
          throw new ApiError(422, "settlement_exceeds_outstanding", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(
      await screen.findByText(
        "That's more than is still owed on this debt, counting payments waiting to be confirmed.",
      ),
    ).toBeTruthy();
    await reopenPayment();
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText("Payment recorded. The debt has gone down.")).toBeTruthy();
    const keys = recordCalls().map((call) => (call[1] as RequestOptions).idempotencyKey);
    expect(keys).toHaveLength(2);
    expect(keys[1]).toMatch(KEY);
    expect(keys[1]).not.toBe(keys[0]);
  });

  it.each([
    [
      "settlement_exceeds_outstanding",
      422,
      "That's more than is still owed on this debt, counting payments waiting to be confirmed.",
    ],
    ["debt_not_open", 409, "This debt is already settled or closed."],
  ] as const)("explains a %s refusal and reads the debt again", async (code, status, message) => {
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && options.method === "POST") {
          throw new ApiError(status, code, "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    const reads = callsTo("/workspaces/w1/debts/d1").length;
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(await screen.findByText(message)).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    await waitFor(() => expect(callsTo("/workspaces/w1/debts/d1").length).toBe(reads + 1));
  });

  it("stops the form, keeping the key, when the key was used for other details", async () => {
    let lost = true;
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && options.method === "POST") {
          if (lost) {
            // Saved on the server, but the reply never arrived.
            lost = false;
            throw new NetworkError();
          }
          throw new ApiError(409, "idempotency_key_reused", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(
      await screen.findByText("Can't reach QRZA. Check your connection and try again."),
    ).toBeTruthy();
    await fireEvent.changeText(screen.getByLabelText("Amount (PKR)"), "450");
    const reads = callsTo("/workspaces/w1/debts/d1").length;
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(
      await screen.findByText(
        "A payment from this screen was already saved. Check Settle up before recording another.",
      ),
    ).toBeTruthy();
    await waitFor(() => expect(callsTo("/workspaces/w1/debts/d1").length).toBe(reads + 1));
    // Nothing more can be sent from here, even once the debt has loaded again.
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
    expect(screen.queryByLabelText("Amount (PKR)")).toBeNull();
    const keys = recordCalls().map((call) => (call[1] as RequestOptions).idempotencyKey);
    expect(keys).toHaveLength(2);
    expect(keys[1]).toBe(keys[0]);
  });

  it("stops the form when the group was archived meanwhile", async () => {
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && options.method === "POST") {
          throw new ApiError(409, "group_archived", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: payUrl });
    await fireEvent.press(await screen.findByRole("radio", { name: "Cash" }));
    const reads = callsTo("/workspaces/w1/debts/d1").length;
    await fireEvent.press(screen.getByRole("button", { name: "Record payment" }));
    expect(
      await screen.findByText("This group is archived, so payments can't be recorded."),
    ).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    await waitFor(() => expect(callsTo("/workspaces/w1/debts/d1").length).toBe(reads + 1));
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
  });

  it("offers no form in an archived group", async () => {
    serve({ archived: ["g1"] });
    await renderRouter("src/app", { initialUrl: payUrl });
    expect(
      await screen.findByText("This group is archived, so payments can't be recorded."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
    expect(callsTo("/workspaces/w1/groups/g1")).toHaveLength(1);
  });

  it("offers nothing on someone else's debt", async () => {
    serve({ debt: { ...debtOf("d1", "u3", "u4", "500.00"), entries: [], settlements: [] } });
    await renderRouter("src/app", { initialUrl: payUrl });
    expect(
      await screen.findByText("Only the two people on a debt can record a payment against it."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
  });
});

describe("ways into settling up", () => {
  it("opens Settle up from the workspace", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Settle up" }));
    await waitFor(() => expect(screen).toHavePathname(settleUrl));
  });

  it("opens Settle up for the group, and lists the group's payments", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("tab", { name: "Payments" }));
    expect(await screen.findByText("You → Sana")).toBeTruthy();
    expect(screen.getByText(/^Bank transfer · Completed · /)).toBeTruthy();
    expect(screen.getByText(/^Cash · Rejected · /)).toBeTruthy();
    // Only this group's payments.
    expect(screen.getAllByText("Sana → You")).toHaveLength(1);
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/settlements", {
      query: { limit: 50, group_id: "g1" },
      signal: expect.any(AbortSignal),
    });
    await fireEvent.press(screen.getByRole("button", { name: "Settle up" }));
    await waitFor(() => expect(screen).toHavePathname(settleUrl));
    expect(await screen.findByText("In Hunza trip")).toBeTruthy();
  });

  it("keeps the group shown when its payments fail to load", async () => {
    serve({
      extra: (path, options) => {
        if (path === "/workspaces/w1/settlements" && !options.query?.status) {
          throw new ApiError(503, "service_unavailable", "server words");
        }
        return undefined;
      },
    });
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1" });
    await fireEvent.press(await screen.findByRole("tab", { name: "Payments" }));
    expect(await screen.findByText("QRZA is busy right now. Try again shortly.")).toBeTruthy();
    expect(screen.getByText("Hunza trip")).toBeTruthy();
    await fireEvent.press(screen.getByRole("tab", { name: "Expenses" }));
    expect(await screen.findByText(/^No expenses yet/)).toBeTruthy();
  });

  function expense(extra: Partial<Expense> = {}): Expense {
    return {
      id: "e1",
      group_id: "g1",
      status: "active",
      title: "Dinner",
      amount: { amount: "1500.00", currency: "PKR" },
      category: { id: "c1", name: "Food" },
      expense_date: "2026-12-17",
      split_method: "equal",
      revision_no: 1,
      version: 1,
      created_by: { id: "u1", display_name: "Ayesha" },
      my_share: "500.00",
      my_net: "1000.00",
      created_at: "2026-12-17T10:00:00Z",
      updated_at: "2026-12-17T10:00:00Z",
      description: null,
      payers: [{ user_id: "u1", amount: "1500.00" }],
      splits: [
        { user_id: "u1", share: "500.00" },
        { user_id: "u3", share: "500.00" },
        { user_id: "u4", share: "500.00" },
      ],
      debts: [
        {
          id: "d1",
          debtor_id: "u3",
          creditor_id: "u1",
          original: "500.00",
          outstanding: "500.00",
          status: "open",
        },
        {
          id: "d5",
          debtor_id: "u4",
          creditor_id: "u3",
          original: "500.00",
          outstanding: "500.00",
          status: "open",
        },
      ],
      has_completed_settlements: false,
      attachments: [],
      ...extra,
    };
  }

  function serveExpense(role: Role) {
    serve({
      role,
      extra: (path) => {
        if (path === "/workspaces/w1/expenses/e1") return expense();
        if (path === "/workspaces/w1/expenses/e1/history") return { items: [] };
        return undefined;
      },
    });
  }

  it("offers Record payment on an expense's open debt of mine only", async () => {
    serveExpense("member");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/expenses/e1" });
    expect(await screen.findByText("Sana owes you")).toBeTruthy();
    const pay = screen.getAllByRole("button", { name: "Record payment" });
    expect(pay).toHaveLength(1);
    await fireEvent.press(pay[0]);
    await waitFor(() => expect(screen).toHavePathname(payUrl));
  });

  it("offers a Viewer Record payment on their own debt too", async () => {
    serveExpense("viewer");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/expenses/e1" });
    expect(await screen.findByText("Sana owes you")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Record payment" })).toHaveLength(1);
  });
});
