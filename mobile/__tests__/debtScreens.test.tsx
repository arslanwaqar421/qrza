import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import type { DebtDetail } from "../src/api/debts";
import { ApiError } from "../src/api/errors";
import type { Group } from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import type { SettlementDetail } from "../src/api/settlements";
import type { Role, Workspace } from "../src/api/workspaces";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: "2026-12-18T00:00:00Z",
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
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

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

const group: Group = {
  id: "g1",
  name: "Hunza trip",
  description: null,
  status: "active",
  created_by: "u1",
  archived_at: null,
  version: 1,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
  is_manager: false,
};

const people = {
  u1: { id: "u1", display_name: "Ayesha" },
  u3: { id: "u3", display_name: "Sana" },
  u4: { id: "u4", display_name: "Bilal" },
};

function debtOf(extra: Partial<DebtDetail> = {}): DebtDetail {
  return {
    id: "d1",
    group_id: "g1",
    expense_id: "e1",
    expense_title: "Dinner",
    debtor: people.u3,
    creditor: people.u4,
    original: { amount: "500.00", currency: "PKR" },
    current: { amount: "500.00", currency: "PKR" },
    outstanding: { amount: "300.00", currency: "PKR" },
    status: "partially_settled",
    created_at: "2026-12-18T09:00:00Z",
    settled_at: null,
    entries: [
      {
        entry_type: "origination",
        amount: "500.00",
        outstanding_after: "500.00",
        settlement_id: null,
        actor_id: "u4",
        created_at: "2026-12-18T09:00:00Z",
      },
      {
        entry_type: "settlement",
        amount: "-200.00",
        outstanding_after: "300.00",
        settlement_id: "s1",
        actor_id: "u4",
        created_at: "2026-12-18T10:00:00Z",
      },
    ],
    settlements: [
      {
        id: "s1",
        amount: "200.00",
        method: "jazzcash",
        status: "completed",
        created_at: "2026-12-18T10:00:00Z",
      },
    ],
    ...extra,
  };
}

const payment: SettlementDetail = {
  id: "s1",
  group_id: "g1",
  debt_id: "d1",
  expense_id: "e1",
  payer: people.u3,
  recipient: people.u4,
  recorded_by: "u3",
  amount: { amount: "200.00", currency: "PKR" },
  method: "jazzcash",
  note: "Sent from my phone",
  status: "completed",
  policy_applied: "recipient_confirmation",
  created_at: "2026-12-18T10:00:00Z",
  completed_at: "2026-12-18T11:00:00Z",
  responded_at: "2026-12-18T11:00:00Z",
  response_note: null,
  attachments: [],
  history: [
    {
      from_status: null,
      to_status: "pending",
      actor_id: "u3",
      note: null,
      created_at: "2026-12-18T10:00:00Z",
    },
    {
      from_status: "pending",
      to_status: "completed",
      actor_id: "u4",
      note: null,
      created_at: "2026-12-18T11:00:00Z",
    },
  ],
};

function serve(role: Role, start: DebtDetail = debtOf(), extra?: Handler) {
  let debt = start;
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/workspaces/w1/debts/d1/write-off" && options.method === "POST") {
      debt = {
        ...debt,
        status: "written_off",
        outstanding: { amount: "0.00", currency: "PKR" },
        settled_at: "2026-12-18T12:00:00Z",
      };
      return debt;
    }
    if (!options.method) {
      if (path === "/workspaces/w1") return workspaceAs(role);
      if (path === "/workspaces/w1/debts/d1") return debt;
      if (path === "/workspaces/w1/groups/g1") return group;
      if (path === "/workspaces/w1/settlements/s1") return payment;
      if (path === "/workspaces/w1/settlements/s2") {
        return {
          ...payment,
          id: "s2",
          status: "pending",
          completed_at: null,
          responded_at: null,
          recipient: people.u1,
          history: [payment.history[0]],
        };
      }
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

const writeOffCalls = () =>
  mockSession.authorized.mock.calls.filter(
    (call) =>
      call[0] === "/workspaces/w1/debts/d1/write-off" &&
      (call[1] as RequestOptions | undefined)?.method === "POST",
  );

async function pressAlertButton(alert: jest.SpyInstance, text: string) {
  const buttons = alert.mock.calls[0][2] as AlertButton[];
  await act(async () => {
    await buttons.find((button) => button.text === text)?.onPress?.();
  });
}

const mockPick = jest.fn();
jest.mock("../src/data/pickImage", () => ({
  pickImage: (source: string) => mockPick(source),
}));
jest.mock("expo/fetch", () => ({
  fetch: async () => ({ ok: true, status: 204 }),
}));
jest.mock("expo-file-system", () => ({ File: class {} }));

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

const debtUrl = "/workspaces/w1/debts/d1";

describe("debt detail", () => {
  it("shows who owes whom, its payments and its history", async () => {
    serve("member");
    await renderRouter("src/app", { initialUrl: debtUrl });
    expect(await screen.findByText("Sana owes Bilal")).toBeTruthy();
    expect(screen.getByText("Dinner · Hunza trip")).toBeTruthy();
    expect(screen.getByLabelText("PKR 300")).toBeTruthy();
    expect(screen.getByText("Partly paid")).toBeTruthy();
    expect(screen.getByText("Debt created")).toBeTruthy();
    expect(screen.getByText("− PKR 200.00")).toBeTruthy();
    // Not a party and not the Owner: no payment and no write-off.
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
    expect(screen.queryByText("Write off")).toBeNull();
  });

  it("opens a payment with its history", async () => {
    serve("member");
    await renderRouter("src/app", { initialUrl: debtUrl });
    await fireEvent.press(await screen.findByRole("button", { name: /^PKR 200.00, JazzCash/ }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/payments/s1"));
    expect(await screen.findByText("Sana paid Bilal")).toBeTruthy();
    expect(screen.getByText("Sent from my phone")).toBeTruthy();
    expect(screen.getByText("Recorded, waiting for confirmation")).toBeTruthy();
    expect(screen.getAllByText("Completed").length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Answer in Settle up" })).toBeNull();
  });

  it("lets a party record a payment", async () => {
    serve("member", debtOf({ debtor: people.u1 }));
    await renderRouter("src/app", { initialUrl: debtUrl });
    expect(await screen.findByText("You owe Bilal")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Record payment" })).toBeTruthy();
  });

  it("lets the Owner write off a debt after confirming", async () => {
    const alert = jest.spyOn(Alert, "alert");
    serve("owner");
    await renderRouter("src/app", { initialUrl: debtUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Write off debt" }));
    expect(alert).toHaveBeenCalledTimes(1);
    expect(alert.mock.calls[0][0]).toBe("Write off PKR 300.00?");
    expect(alert.mock.calls[0][1]).toContain("Sana will no longer owe Bilal PKR 300.00");
    expect(writeOffCalls()).toHaveLength(0);
    await pressAlertButton(alert, "Write off");
    expect(writeOffCalls()).toHaveLength(1);
    expect(await screen.findByText("Written off")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Write off debt" })).toBeNull();
  });

  it("sends nothing when the Owner keeps the debt", async () => {
    const alert = jest.spyOn(Alert, "alert");
    serve("owner");
    await renderRouter("src/app", { initialUrl: debtUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Write off debt" }));
    await pressAlertButton(alert, "Keep the debt");
    expect(writeOffCalls()).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Write off debt" })).toBeTruthy();
  });

  it("never offers a write-off on a debt the Owner owes", async () => {
    serve("owner", debtOf({ debtor: people.u1 }));
    await renderRouter("src/app", { initialUrl: debtUrl });
    expect(await screen.findByText("You owe Bilal")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Write off debt" })).toBeNull();
  });

  it("explains a pending payment instead of offering a write-off", async () => {
    serve(
      "owner",
      debtOf({
        settlements: [
          {
            id: "s2",
            amount: "50.00",
            method: "cash",
            status: "pending",
            created_at: "2026-12-18T11:00:00Z",
          },
        ],
      }),
    );
    await renderRouter("src/app", { initialUrl: debtUrl });
    expect(await screen.findByText(/waiting for an answer/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Write off debt" })).toBeNull();
  });

  it("shows the server's refusal in words and reads the debt again", async () => {
    const alert = jest.spyOn(Alert, "alert");
    serve("owner", debtOf(), (path, options) => {
      if (path.endsWith("/write-off") && options.method === "POST") {
        throw new ApiError(409, "pending_settlements_exist", "x");
      }
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: debtUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Write off debt" }));
    const reads = () =>
      mockSession.authorized.mock.calls.filter((call) => call[0] === "/workspaces/w1/debts/d1")
        .length;
    const before = reads();
    await pressAlertButton(alert, "Write off");
    expect(await screen.findByText(/A payment on this debt is waiting for an answer/)).toBeTruthy();
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
  });

  const reads = () =>
    mockSession.authorized.mock.calls.filter((call) => call[0] === "/workspaces/w1/debts/d1")
      .length;

  it("reads the debt again after a write-off", async () => {
    const alert = jest.spyOn(Alert, "alert");
    serve("owner");
    await renderRouter("src/app", { initialUrl: debtUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Write off debt" }));
    const before = reads();
    await pressAlertButton(alert, "Write off");
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
  });

  it("says the debt changed when a write-off is refused as not open", async () => {
    const alert = jest.spyOn(Alert, "alert");
    serve("owner", debtOf(), (path, options) => {
      if (path.endsWith("/write-off") && options.method === "POST") {
        throw new ApiError(409, "debt_not_open", "x");
      }
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: debtUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Write off debt" }));
    await pressAlertButton(alert, "Write off");
    expect(await screen.findByText(/This debt has changed since it was opened/)).toBeTruthy();
  });

  it("reads everything again when the group was archived meanwhile", async () => {
    const alert = jest.spyOn(Alert, "alert");
    let archived = false;
    serve("owner", debtOf(), (path, options) => {
      if (path.endsWith("/write-off") && options.method === "POST") {
        archived = true;
        throw new ApiError(409, "group_archived", "x");
      }
      if (path === "/workspaces/w1/groups/g1" && archived) return { ...group, status: "archived" };
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: debtUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Write off debt" }));
    await pressAlertButton(alert, "Write off");
    expect(
      await screen.findByText("This group is archived, so debts can't be written off."),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Write off debt" })).toBeNull();
  });

  it("offers nothing more once the debt is gone", async () => {
    const alert = jest.spyOn(Alert, "alert");
    let gone = false;
    serve("owner", debtOf(), (path, options) => {
      if (path.endsWith("/write-off") && options.method === "POST") {
        gone = true;
        throw new ApiError(404, "debt_not_found", "x");
      }
      if (path === "/workspaces/w1/debts/d1" && gone) throw new ApiError(404, "debt_not_found", "x");
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: debtUrl });
    await fireEvent.press(await screen.findByRole("button", { name: "Write off debt" }));
    await pressAlertButton(alert, "Write off");
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Write off debt" })).toBeNull(),
    );
  });
});

describe("payment detail", () => {
  it("sends the recipient of a pending payment to Settle up to answer it", async () => {
    serve("member");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/payments/s2" });
    await fireEvent.press(await screen.findByRole("button", { name: "Answer in Settle up" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/settle"));
  });

  it("lets a Viewer answer a payment made to them", async () => {
    serve("viewer");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/payments/s2" });
    expect(await screen.findByText("Sana paid you")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Answer in Settle up" })).toBeTruthy();
  });

  it("opens the debt it pays", async () => {
    serve("member");
    await renderRouter("src/app", { initialUrl: "/workspaces/w1/payments/s1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Open debt" }));
    await waitFor(() => expect(screen).toHavePathname(debtUrl));
  });

  describe("proof", () => {
    const attach = "/workspaces/w1/settlements/s2/attachments";
    const proof = (file_id: string, attached_by: string, attached_at: string) => ({
      file_id,
      content_type: "image/jpeg",
      size_bytes: 2 * 1024 * 1024,
      attached_by,
      attached_at,
    });
    const picked = {
      status: "picked",
      image: { uri: "file:///p.jpg", type: "image/jpeg", size: 10 },
    };
    /** The pending payment to me (s2), carrying these proofs and changes. */
    const s2With = (attachments: ReturnType<typeof proof>[], extra: Partial<SettlementDetail> = {}) =>
      (path: string, options: RequestOptions) =>
        path === "/workspaces/w1/settlements/s2" && !options.method
          ? {
              ...payment,
              id: "s2",
              status: "pending",
              completed_at: null,
              responded_at: null,
              recipient: people.u1,
              history: [payment.history[0]],
              attachments,
              ...extra,
            }
          : undefined;
    const open = () => renderRouter("src/app", { initialUrl: "/workspaces/w1/payments/s2" });

    it("says when there is none, and offers adding to the recipient", async () => {
      serve("member");
      await open();
      expect(await screen.findByText("No proofs yet.")).toBeTruthy();
      expect(screen.getByRole("header", { name: "Proof" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Add proof" })).toBeTruthy();
    });

    it("lists proofs with size and who added them, with no remove action", async () => {
      serve(
        "member",
        debtOf(),
        s2With([proof("f2", "u1", "2026-12-19T10:00:00Z"), proof("f1", "u3", "2026-12-18T10:00:00Z")]),
      );
      await open();
      expect(await screen.findByRole("button", { name: /^Proof 1, Sana · .*2\.0 MB$/ })).toBeTruthy();
      expect(screen.getByRole("button", { name: /^Proof 2, You · / })).toBeTruthy();
      expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
    });

    it("offers no adding to someone who is not on the payment", async () => {
      serve("member");
      await renderRouter("src/app", { initialUrl: "/workspaces/w1/payments/s1" });
      expect(await screen.findByText("No proofs yet.")).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Add proof" })).toBeNull();
    });

    it("offers a Viewer no adding", async () => {
      serve("viewer");
      await open();
      expect(await screen.findByText("No proofs yet.")).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Add proof" })).toBeNull();
    });

    it("offers no adding at 3 proofs", async () => {
      const full = ["a", "b", "c"].map((id) => proof(id, "u1", "2026-12-18T10:00:00Z"));
      serve("member", debtOf(), s2With(full));
      await open();
      expect(await screen.findByRole("button", { name: /^Proof 3,/ })).toBeTruthy();
      expect(screen.queryByRole("button", { name: "Add proof" })).toBeNull();
    });

    it("warns that a proof can't be removed before the picker, then uploads and lists it", async () => {
      let attached = false;
      serve("member", debtOf(), (path, options) => {
        if (path === "/workspaces/w1/uploads") {
          return { file_id: "f1", url: "https://s.example", fields: {}, expires_at: "" };
        }
        if (path.endsWith("/complete")) return {};
        if (path === attach) {
          attached = true;
          return {};
        }
        return s2With(attached ? [proof("f1", "u1", "2026-12-18T10:00:00Z")] : [])(path, options);
      });
      mockPick.mockResolvedValue(picked);
      await open();
      await fireEvent.press(await screen.findByRole("button", { name: "Add proof" }));
      expect(screen.getByText("A proof can't be removed once it's added.")).toBeTruthy();
      expect(mockPick).not.toHaveBeenCalled();
      await fireEvent.press(screen.getByRole("button", { name: "Choose from photos" }));
      expect(mockPick).toHaveBeenCalledWith("library");
      expect(await screen.findByRole("button", { name: /^Proof 1, You/ })).toBeTruthy();
      expect(mockSession.authorized).toHaveBeenCalledWith(
        "/workspaces/w1/uploads",
        expect.objectContaining({ body: expect.objectContaining({ purpose: "settlement_proof" }) }),
      );
      expect(mockSession.authorized).toHaveBeenCalledWith(attach, {
        method: "POST",
        body: { file_id: "f1" },
        signal: expect.any(AbortSignal),
      });
      expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
    });

    it("words settlement_closed and loads the payment again, so adding goes away", async () => {
      let closed = false;
      serve("member", debtOf(), (path, options) => {
        if (path === "/workspaces/w1/uploads") {
          return { file_id: "f1", url: "https://s.example", fields: {}, expires_at: "" };
        }
        if (path.endsWith("/complete")) return {};
        if (path === attach) {
          closed = true;
          throw new ApiError(409, "settlement_closed", null);
        }
        return s2With([], { status: closed ? "cancelled" : "pending" })(path, options);
      });
      mockPick.mockResolvedValue(picked);
      await open();
      await fireEvent.press(await screen.findByRole("button", { name: "Add proof" }));
      await fireEvent.press(screen.getByRole("button", { name: "Choose a file" }));
      expect(
        await screen.findByText("This payment was cancelled or rejected, so no proof can be added."),
      ).toBeTruthy();
      await waitFor(() => expect(screen.queryByRole("button", { name: "Add proof" })).toBeNull());
    });
  });
});
