import { getDebt, isPayable, listMyDebts, myBalances } from "../src/api/debts";
import { ApiError, messageFor } from "../src/api/errors";
import {
  cancelSettlement,
  confirmSettlement,
  listSettlements,
  listSettlementsPage,
  METHOD_LABELS,
  METHODS,
  type NewSettlement,
  recordSettlement,
  rejectSettlement,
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
      .mockResolvedValueOnce({ items: [{ id: "s1" }], next_offset: 200 })
      .mockResolvedValueOnce({ items: [{ id: "s2" }], next_offset: null });
    const controller = new AbortController();
    await expect(
      listSettlements("w1", controller.signal, { status: "pending", group_id: undefined }),
    ).resolves.toEqual([{ id: "s1" }, { id: "s2" }]);
    expect(mockAuthorized).toHaveBeenNthCalledWith(1, "/workspaces/w1/settlements", {
      query: { status: "pending", limit: 200 },
      signal: controller.signal,
    });
    expect(mockAuthorized).toHaveBeenNthCalledWith(2, "/workspaces/w1/settlements", {
      query: { status: "pending", limit: 200, offset: 200 },
      signal: controller.signal,
    });
  });

  it("reads the newest page of a group's payments", async () => {
    mockAuthorized.mockResolvedValue({ items: [], next_offset: null });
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
    mockAuthorized.mockResolvedValue({ items: [{ id: "d1" }], next_offset: null });
    await expect(listMyDebts("w#1", undefined, { group_id: "g1" })).resolves.toEqual([
      { id: "d1" },
    ]);
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%231/debts", {
      query: { group_id: "g1", limit: 200 },
      signal: undefined,
    });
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

describe("payment error messages", () => {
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
      "This payment was already sent with different details. Check it and save again.",
    ],
  ])("words %s in the app's own words", (code, message) => {
    expect(messageFor(new ApiError(409, code, "server words"))).toBe(message);
  });
});
