import { messageFor, ApiError } from "../src/api/errors";
import {
  canAttachReceipt,
  canChange,
  canRemoveReceipt,
  EXPENSE_PAGE_LIMIT,
  EXPENSE_PAGE_MAX,
  getExpense,
  getExpenseHistory,
  listGroupExpenses,
  REASON_MAX,
  reverseExpense,
} from "../src/api/expenses";
import { request } from "../src/api/http";
import { myNetText } from "../src/data/expenseText";
import { formatDay } from "../src/data/dates";
import { nameError, reasonError } from "../src/data/textRules";

const mockAuthorized = jest.fn();
jest.mock("../src/auth/session", () => ({
  session: { authorized: (...args: unknown[]) => mockAuthorized(...args) },
}));

afterEach(() => mockAuthorized.mockReset());

describe("expenses API", () => {
  it("asks for one page of a group's expenses, with encoded ids", async () => {
    mockAuthorized.mockResolvedValue({ data: [], next_cursor: "c1" });
    const page = await listGroupExpenses("w/1", "g?1");
    expect(page).toEqual({ data: [], next_cursor: "c1" });
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%2F1/groups/g%3F1/expenses", {
      query: { limit: EXPENSE_PAGE_LIMIT },
      signal: undefined,
    });
    expect(EXPENSE_PAGE_LIMIT).toBe(50);
  });

  it("asks for a later page by the cursor the last one gave", async () => {
    mockAuthorized.mockResolvedValue({ data: [], next_cursor: null });
    const controller = new AbortController();
    await listGroupExpenses("w1", "g1", controller.signal, "c1");
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/groups/g1/expenses", {
      query: { limit: 50, cursor: "c1" },
      signal: controller.signal,
    });
  });

  it("sends the search and filters that are set, and only those", async () => {
    mockAuthorized.mockResolvedValue({ data: [], next_cursor: null });
    const filters = {
      q: "jeep",
      paid_by: "u1",
      category_id: "c1",
      from: "2026-12-01",
      to: "2026-12-31",
    };
    await listGroupExpenses("w1", "g1", undefined, "n1", 50, filters);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/groups/g1/expenses", {
      query: { ...filters, limit: 50, cursor: "n1" },
      signal: undefined,
    });
    await listGroupExpenses("w1", "g1", undefined, null, 50, { q: "", paid_by: undefined });
    expect(mockAuthorized.mock.lastCall?.[1].query).toStrictEqual({ limit: 50 });
  });

  it("reads an expense and its history by encoded id", async () => {
    mockAuthorized.mockResolvedValueOnce({ id: "e#1" });
    await getExpense("w1", "e#1");
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/expenses/e%231", {
      signal: undefined,
    });
    mockAuthorized.mockResolvedValueOnce({ items: [{ revision_no: 1 }] });
    await expect(getExpenseHistory("w1", "e/1")).resolves.toEqual([{ revision_no: 1 }]);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/expenses/e%2F1/history", {
      signal: undefined,
    });
  });

  it("asks for more rows at once, up to the API's largest page", async () => {
    mockAuthorized.mockResolvedValue({ data: [], next_cursor: null });
    await listGroupExpenses("w1", "g1", undefined, null, 80);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/groups/g1/expenses", {
      query: { limit: 80 },
      signal: undefined,
    });
    await listGroupExpenses("w1", "g1", undefined, null, 500);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/groups/g1/expenses", {
      query: { limit: EXPENSE_PAGE_MAX },
      signal: undefined,
    });
    expect(EXPENSE_PAGE_MAX).toBe(100);
  });

  it.each([0, -1, 1.5, Number.NaN, 2 ** 53, "3"])(
    "refuses to reverse with a revision of %p, sending nothing",
    async (revision) => {
      await expect(
        reverseExpense("w1", { id: "e1", revision_no: revision as number }, "Entered twice"),
      ).rejects.toThrow("invalid_revision");
      expect(mockAuthorized).not.toHaveBeenCalled();
    },
  );

  it("reverses with the reason and the revision read as If-Match", async () => {
    mockAuthorized.mockResolvedValue({});
    await reverseExpense("w1", { id: "e/1", revision_no: 3 }, "Entered twice\nby mistake");
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/expenses/e%2F1/reverse", {
      method: "POST",
      body: { reason: "Entered twice\nby mistake" },
      ifMatch: '"3"',
    });
  });
});

describe("request If-Match", () => {
  const fetchMock = jest.fn();
  beforeEach(() => {
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    fetchMock.mockReset();
  });

  it("sends If-Match only when asked", async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await request("/x", { method: "POST", body: {}, ifMatch: '"7"' });
    expect(fetchMock.mock.calls[0][1].headers["If-Match"]).toBe('"7"');
    fetchMock.mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await request("/x");
    expect(fetchMock.mock.calls[1][1].headers).not.toHaveProperty("If-Match");
  });
});

describe("canChange", () => {
  const expense = {
    status: "active" as const,
    created_by: { id: "u1", display_name: "Ayesha" },
    has_completed_settlements: false,
  };

  it("lets the creator who is a Member reverse", () => {
    expect(canChange(expense, "u1", "member", true, true)).toBe(true);
  });

  it("lets an Owner or Admin reverse someone else's", () => {
    expect(canChange(expense, "u2", "owner", true, true)).toBe(true);
    expect(canChange(expense, "u2", "admin", true, true)).toBe(true);
  });

  it("doesn't let another Member reverse", () => {
    expect(canChange(expense, "u2", "member", true, true)).toBe(false);
    expect(canChange(expense, null, "member", true, true)).toBe(false);
  });

  it("never lets a Viewer reverse, even their own", () => {
    expect(canChange(expense, "u1", "viewer", true, true)).toBe(false);
  });

  it("refuses when reversed, settled against, or archived", () => {
    expect(canChange({ ...expense, status: "reversed" }, "u1", "owner", true, true)).toBe(false);
    expect(
      canChange({ ...expense, has_completed_settlements: true }, "u1", "owner", true, true),
    ).toBe(false);
    expect(canChange(expense, "u1", "owner", false, true)).toBe(false);
    expect(canChange(expense, "u1", "owner", true, false)).toBe(false);
  });
});

describe("who may add and remove receipts", () => {
  const file = {
    file_id: "f1",
    content_type: "image/jpeg",
    size_bytes: 1,
    attached_by: "u1",
    attached_at: "2026-12-24T00:00:00Z",
  };
  const expense = {
    status: "active" as const,
    created_by: { id: "u1", display_name: "Ayesha" },
    payers: [{ user_id: "u2", amount: "10.00" }],
    splits: [{ user_id: "u3", share: "10.00" }],
    attachments: [],
  };
  const workspace = { status: "active" as const, role: "member" as const };
  const group = { status: "active" as const };
  const participants = ["u1", "u2", "u3", "u4"].map((user_id) => ({
    user_id,
    role: "member" as const,
    status: "active" as const,
  }));
  const add = (me: string | null, over = {}) =>
    canAttachReceipt({ ...expense, ...over }, me, workspace, group, participants);

  it("lets the creator, payers and split people add, up to ten", () => {
    expect([add("u1"), add("u2"), add("u3"), add("u4"), add(null)]).toEqual([
      true,
      true,
      true,
      false,
      false,
    ]);
    expect(add("u1", { attachments: Array(9).fill(file) })).toBe(true);
    expect(add("u1", { attachments: Array(10).fill(file) })).toBe(false);
    expect(add("u1", { status: "reversed" })).toBe(false);
  });

  it.each([
    ["a workspace Viewer", { ...workspace, role: "viewer" as const }, group, participants],
    ["an archived workspace", { ...workspace, status: "archived" as const }, group, participants],
    ["an archived group", workspace, { status: "archived" as const }, participants],
    ["a group Viewer", workspace, group, [{ ...participants[0], role: "viewer" as const }]],
    ["someone who left", workspace, group, [{ ...participants[0], status: "left" as const }]],
    ["someone outside the group", workspace, group, []],
  ])("offers %s neither", (_name, ws, g, people) => {
    expect(canAttachReceipt(expense, "u1", ws, g, people)).toBe(false);
    expect(canRemoveReceipt(file, expense, "u1", ws, g, people)).toBe(false);
  });

  it("lets who attached it, an Owner or an Admin remove it", () => {
    const remove = (me: string, role: "member" | "admin" | "owner") =>
      canRemoveReceipt(file, expense, me, { ...workspace, role }, group, participants);
    expect(remove("u1", "member")).toBe(true);
    expect(remove("u2", "member")).toBe(false);
    expect(remove("u4", "admin")).toBe(true);
    expect(remove("u4", "owner")).toBe(true);
  });
});

describe("expense text", () => {
  const base = {
    status: "active" as const,
    my_share: "500.00",
    my_net: "0.00",
    amount: { amount: "1500.00", currency: "PKR" },
  };

  it("says where an expense leaves me", () => {
    // The net is fixed when the expense is recorded, so it never says what is still owed.
    expect(myNetText({ ...base, my_net: "1000.00" })).toBe("You lent PKR 1,000.00");
    expect(myNetText({ ...base, my_net: "-500.00" })).toBe("You borrowed PKR 500.00");
    expect(myNetText(base)).toBe("You paid your share");
    expect(myNetText({ ...base, my_net: "-0.00" })).toBe("You paid your share");
    expect(myNetText({ ...base, my_share: "0.00" })).toBe("Not involved");
    expect(myNetText({ ...base, my_share: "0", my_net: "-0.00" })).toBe("Not involved");
    expect(myNetText({ ...base, status: "reversed", my_net: "-500.00" })).toBe("Reversed");
    expect(myNetText({ ...base, my_net: "1e3" })).toBe("Balance unavailable");
    expect(myNetText({ ...base, my_share: "abc" })).toBe("Balance unavailable");
    expect(myNetText({ ...base, my_share: "", my_net: "100.00" })).toBe("Balance unavailable");
    expect(myNetText({ ...base, my_share: "-1.00" })).toBe("Balance unavailable");
  });

  it("shows a calendar day without a time zone", () => {
    expect(formatDay("2026-12-01")).toBe("1 Dec 2026");
    expect(formatDay("2026-13-01")).toBe("2026-13-01");
  });

  it("checks a reason like the API", () => {
    expect(reasonError("  ", REASON_MAX)).toBe("Enter a reason.");
    expect(reasonError("Line one\r\nline two", REASON_MAX)).toBeUndefined();
    expect(reasonError("😀".repeat(REASON_MAX), REASON_MAX)).toBeUndefined();
    expect(reasonError("a".repeat(REASON_MAX + 1), REASON_MAX)).toBe("Use at most 500 characters.");
    expect(reasonError("bad\u0007bell", REASON_MAX)).toBe("Remove hidden or control characters.");
    expect(reasonError("rtl\u202Eoverride", REASON_MAX)).toBe(
      "Remove hidden or control characters.",
    );
    expect(reasonError("isolate\u2067", REASON_MAX)).toBe("Remove hidden or control characters.");
    expect(reasonError("private\uE000use", REASON_MAX)).toBe(
      "Remove hidden or control characters.",
    );
  });

  it("allows the format characters the API allows in a reason", () => {
    // Zero-width non-joiner, as Urdu writes it.
    expect(reasonError("ab\u200Ccd", REASON_MAX)).toBeUndefined();
    // Zero-width joiners inside a family emoji.
    expect(reasonError("Family \u{1F468}\u200D\u{1F469}\u200D\u{1F467}", REASON_MAX)).toBeUndefined();
  });

  it("keeps the stricter rule for group and workspace names, as their API does", () => {
    expect(nameError("ab\u200Ccd", 80)).toBe("Remove hidden or control characters.");
  });

  it("has the app's own words for expense refusals", () => {
    expect(messageFor(new ApiError(409, "settlements_exist", "server words"))).toBe(
      "Money has already been settled against this expense, so it can't be changed.",
    );
    expect(messageFor(new ApiError(412, "version_conflict", "server words"))).toBe(
      "Someone changed this expense. It has been reloaded, so check it and try again.",
    );
    for (const code of [
      "expense_not_found",
      "precondition_required",
      "expense_reversed",
      "invalid_expense",
      "invalid_money",
    ]) {
      expect(messageFor(new ApiError(400, code, "server words"))).not.toBe(
        "Something went wrong. Try again.",
      );
    }
  });
});
