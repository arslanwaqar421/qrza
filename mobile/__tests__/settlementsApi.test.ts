import { getDebt, isPayable, listMyDebts, listMyOpenDebts, myBalances } from "../src/api/debts";
import { ApiError, messageFor, TooManyItemsError } from "../src/api/errors";
import {
  canAttachProof,
  cancelSettlement,
  confirmSettlement,
  listSettlements,
  listSettlementsPage,
  METHOD_LABELS,
  METHODS,
  type NewSettlement,
  recordSettlement,
  rejectSettlement,
  type SettlementStatus,
  STATUS_LABELS,
} from "../src/api/settlements";

const mockAuthorized = jest.fn();
jest.mock("../src/auth/session", () => ({
  session: { authorized: (...args: unknown[]) => mockAuthorized(...args) },
}));

afterEach(() => mockAuthorized.mockReset());

const payment: NewSettlement = {
  debt_id: "d1",
  amount: { amount: "500.00", currency: "PKR" },
  method: "jazzcash",
  note: null,
};

describe("settlements", () => {
  it("records a payment with its idempotency key, in an encoded workspace", async () => {
    mockAuthorized.mockResolvedValue({ id: "s1" });
    await expect(recordSettlement("w/1", payment, "key_0123456789abcdef")).resolves.toEqual({
      id: "s1",
    });
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%2F1/settlements", {
      method: "POST",
      body: payment,
      idempotencyKey: "key_0123456789abcdef",
    });
  });

  it("lists every page with the filters given, leaving out undefined ones", async () => {
    mockAuthorized
      .mockResolvedValueOnce({ data: [{ id: "s1" }], next_cursor: "c1" })
      .mockResolvedValueOnce({ data: [{ id: "s2" }], next_cursor: null });
    const controller = new AbortController();
    await expect(
      listSettlements("w1", controller.signal, { status: "pending", group_id: undefined }),
    ).resolves.toEqual([{ id: "s1" }, { id: "s2" }]);
    expect(mockAuthorized).toHaveBeenNthCalledWith(1, "/workspaces/w1/settlements", {
      query: { status: "pending", limit: 100 },
      signal: controller.signal,
    });
    expect(mockAuthorized).toHaveBeenNthCalledWith(2, "/workspaces/w1/settlements", {
      query: { status: "pending", limit: 100, cursor: "c1" },
      signal: controller.signal,
    });
  });

  it("reads the newest page of a group's payments", async () => {
    mockAuthorized.mockResolvedValue({ data: [], next_cursor: null });
    await listSettlementsPage("w1", { group_id: "g1", role: undefined });
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/settlements", {
      query: { limit: 50, group_id: "g1" },
      signal: undefined,
    });
  });

  it("confirms, rejects and cancels by encoded id", async () => {
    mockAuthorized.mockResolvedValue({});
    await confirmSettlement("w1", "s/1");
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/settlements/s%2F1/confirm", {
      method: "POST",
    });
    await rejectSettlement("w1", "s1", "Not in my account");
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/settlements/s1/reject", {
      method: "POST",
      body: { note: "Not in my account" },
    });
    await rejectSettlement("w1", "s1", null);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/settlements/s1/reject", {
      method: "POST",
      body: {},
    });
    await cancelSettlement("w1", "s?1");
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/settlements/s%3F1/cancel", {
      method: "POST",
    });
  });

  it("names every method and status", () => {
    expect(METHODS.map((method) => METHOD_LABELS[method])).toEqual([
      "Bank transfer",
      "JazzCash",
      "Easypaisa",
      "SadaPay",
      "NayaPay",
      "Cash",
      "Other",
    ]);
    expect(STATUS_LABELS.pending).toBe("Waiting for confirmation");
    expect(STATUS_LABELS.completed).toBe("Completed");
  });
});

describe("debts and balances", () => {
  it("lists my debts with filters, every page", async () => {
    mockAuthorized.mockResolvedValue({ data: [{ id: "d1" }], next_cursor: null });
    await expect(listMyDebts("w#1", undefined, { group_id: "g1" })).resolves.toEqual([
      { id: "d1" },
    ]);
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%231/debts", {
      query: { group_id: "g1", limit: 100 },
      signal: undefined,
    });
  });

  it("lists only payable debts, one request per status, each debt once", async () => {
    const debt = (id: string, created_at: string, status: string) => ({ id, created_at, status });
    mockAuthorized.mockImplementation(async (_path: string, options: { query: { status: string } }) =>
      options.query.status === "open"
        ? { data: [debt("d1", "2026-12-17T00:00:00Z", "open"), debt("d2", "2026-12-18T00:00:00Z", "open")], next_cursor: null }
        : {
            // d2 was partly paid between the two reads.
            data: [debt("d2", "2026-12-18T00:00:00Z", "partially_settled"), debt("d3", "2026-12-16T00:00:00Z", "partially_settled")],
            next_cursor: null,
          },
    );
    const found = await listMyOpenDebts("w1", undefined, { group_id: "g1" });
    expect(found.map((d) => d.id)).toEqual(["d2", "d1", "d3"]);
    expect(mockAuthorized).toHaveBeenCalledTimes(2);
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/debts", {
      query: { group_id: "g1", status: "open", limit: 100 },
      signal: undefined,
    });
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/debts", {
      query: { group_id: "g1", status: "partially_settled", limit: 100 },
      signal: undefined,
    });
  });

  it("refuses a list longer than the page limit instead of cutting it short", async () => {
    mockAuthorized.mockImplementation(async (_path: string, options: { query: { cursor?: string } }) => ({
      data: [{ id: `d${options.query.cursor ?? ""}` }],
      next_cursor: `${options.query.cursor ?? ""}x`,
    }));
    const error = await listMyDebts("w1").catch((reason: unknown) => reason);
    expect(error).toBeInstanceOf(TooManyItemsError);
    expect(mockAuthorized).toHaveBeenCalledTimes(20);
    expect(messageFor(error)).toBe(
      "This list is too long for the app to show in full, so it isn't shown.",
    );
  });

  it("reads all twenty pages when the last one ends", async () => {
    mockAuthorized.mockImplementation(async (_path: string, options: { query: { cursor?: string } }) => {
      const page = Number(options.query.cursor ?? 0);
      return { data: [{ id: `d${String(page)}` }], next_cursor: page < 19 ? String(page + 1) : null };
    });
    await expect(listMyDebts("w1")).resolves.toHaveLength(20);
  });

  it("reads one debt and my balances", async () => {
    mockAuthorized.mockResolvedValue({});
    const controller = new AbortController();
    await getDebt("w1", "d/1", controller.signal);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/debts/d%2F1", {
      signal: controller.signal,
    });
    await myBalances("w1", controller.signal);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/balances/me", {
      signal: controller.signal,
    });
  });

  it("treats only open and partly paid debts as payable", () => {
    expect(isPayable({ status: "open" })).toBe(true);
    expect(isPayable({ status: "partially_settled" })).toBe(true);
    expect(isPayable({ status: "settled" })).toBe(false);
    expect(isPayable({ status: "written_off" })).toBe(false);
    expect(isPayable({ status: "superseded" })).toBe(false);
  });
});

describe("who may add a proof", () => {
  const proof = (file_id: string) => ({
    file_id,
    content_type: "image/jpeg",
    size_bytes: 1000,
    attached_by: "u1",
    attached_at: "2026-12-18T10:00:00Z",
  });
  const base = {
    status: "completed" as SettlementStatus,
    payer: { id: "u1", display_name: "Ayesha" },
    recipient: { id: "u2", display_name: "Sana" },
    attachments: [] as ReturnType<typeof proof>[],
  };
  const active = { status: "active" as const, role: "member" as const };
  const group = { status: "active" as const };

  it("lets the payer and the recipient, and nobody else", () => {
    expect(canAttachProof(base, "u1", active, group)).toBe(true);
    expect(canAttachProof(base, "u2", active, group)).toBe(true);
    expect(canAttachProof(base, "u3", active, group)).toBe(false);
    expect(canAttachProof(base, null, active, group)).toBe(false);
  });

  it("refuses a Viewer and an archived workspace", () => {
    expect(canAttachProof(base, "u1", { ...active, role: "viewer" }, group)).toBe(false);
    expect(canAttachProof(base, "u1", { ...active, status: "archived" }, group)).toBe(false);
  });

  it.each([
    ["pending", true],
    ["completed", true],
    ["rejected", false],
    ["cancelled", false],
  ] as const)("a %s payment: %s", (status, allowed) => {
    expect(canAttachProof({ ...base, status }, "u1", active, group)).toBe(allowed);
  });

  it("stops at 3 proofs", () => {
    const two = [proof("a"), proof("b")];
    expect(canAttachProof({ ...base, attachments: two }, "u1", active, group)).toBe(true);
    const three = [...two, proof("c")];
    expect(canAttachProof({ ...base, attachments: three }, "u1", active, group)).toBe(false);
  });

  it("refuses an archived group but not one that couldn't be read", () => {
    expect(canAttachProof(base, "u1", active, { status: "archived" })).toBe(false);
    expect(canAttachProof(base, "u1", active, null)).toBe(true);
  });
});

describe("payment error messages", () => {
  it("words settlement_closed", () => {
    expect(messageFor(new ApiError(409, "settlement_closed", "server words"))).toBe(
      "This payment was cancelled or rejected, so no proof can be added.",
    );
  });

  it.each([
    ["settlement_not_pending", "This payment has already been answered or cancelled."],
    [
      "settlement_exceeds_outstanding",
      "That's more than is still owed on this debt, counting payments waiting to be confirmed.",
    ],
    [
      "not_settlement_recipient",
      "Only the person receiving the money can confirm or reject this payment.",
    ],
    ["not_settlement_payer", "Only the person who recorded this payment can cancel it."],
    ["debt_not_open", "This debt is already settled or closed."],
    ["group_archived", "This group is archived, so it can't be changed."],
    [
      "idempotency_key_reused",
      "A payment from this screen was already saved. Check Settle up before recording another.",
    ],
  ])("words %s in the app's own words", (code, message) => {
    expect(messageFor(new ApiError(409, code, "server words"))).toBe(message);
  });
});
