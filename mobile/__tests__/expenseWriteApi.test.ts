import { listCategories } from "../src/api/categories";
import {
  createExpense,
  editExpense,
  type ExpenseInput,
  previewSplit,
  whyCantAddExpense,
} from "../src/api/expenses";
import { expenseNotesError, expenseTitleError } from "../src/data/textRules";

const mockAuthorized = jest.fn();
jest.mock("../src/auth/session", () => ({
  session: { authorized: (...args: unknown[]) => mockAuthorized(...args) },
}));

afterEach(() => mockAuthorized.mockReset());

const body: ExpenseInput = {
  title: "Dinner",
  description: null,
  category_id: "c1",
  expense_date: "2026-12-18",
  amount: { amount: "1500.00", currency: "PKR" },
  payers: [{ user_id: "u1", amount: "1500.00" }],
  split: { method: "equal", participants: [{ user_id: "u1" }, { user_id: "u3" }] },
};

describe("adding and editing expenses", () => {
  it("creates an expense in the group with its idempotency key, with encoded ids", async () => {
    mockAuthorized.mockResolvedValue({ id: "e1" });
    await expect(createExpense("w/1", "g?1", body, "key_0123456789abcdef")).resolves.toEqual({
      id: "e1",
    });
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%2F1/groups/g%3F1/expenses", {
      method: "POST",
      body,
      idempotencyKey: "key_0123456789abcdef",
    });
  });

  it("edits with the revision read as If-Match, and the reason when there is one", async () => {
    mockAuthorized.mockResolvedValue({});
    await editExpense("w1", { id: "e/1", revision_no: 4 }, body, "Wrong amount");
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/expenses/e%2F1", {
      method: "PUT",
      body: { ...body, reason: "Wrong amount" },
      ifMatch: '"4"',
    });
    await editExpense("w1", { id: "e1", revision_no: 4 }, body, null);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/expenses/e1", {
      method: "PUT",
      body,
      ifMatch: '"4"',
    });
  });

  it.each([0, -2, 2.5, Number.NaN, "4"])(
    "refuses to edit with a revision of %p, sending nothing",
    async (revision) => {
      await expect(
        editExpense("w1", { id: "e1", revision_no: revision as number }, body),
      ).rejects.toThrow("invalid_revision");
      expect(mockAuthorized).not.toHaveBeenCalled();
    },
  );

  it("previews a split for the group without saving", async () => {
    const answer = { currency: "PKR", shares: [], debts: [] };
    mockAuthorized.mockResolvedValue(answer);
    const controller = new AbortController();
    const ledger = { amount: body.amount, payers: body.payers, split: body.split };
    await expect(previewSplit("w#1", "g1", ledger, controller.signal)).resolves.toBe(answer);
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w%231/expenses/preview-split", {
      method: "POST",
      body: { group_id: "g1", ...ledger },
      signal: controller.signal,
    });
  });

  it("lists every page of a workspace's categories", async () => {
    mockAuthorized
      .mockResolvedValueOnce({ items: [{ id: "c1" }], next_offset: 200 })
      .mockResolvedValueOnce({ items: [{ id: "c2" }], next_offset: null });
    await expect(listCategories("w/1")).resolves.toEqual([{ id: "c1" }, { id: "c2" }]);
    expect(mockAuthorized).toHaveBeenNthCalledWith(1, "/workspaces/w%2F1/categories", {
      query: { limit: 200 },
      signal: undefined,
    });
    expect(mockAuthorized).toHaveBeenNthCalledWith(2, "/workspaces/w%2F1/categories", {
      query: { limit: 200, offset: 200 },
      signal: undefined,
    });
  });
});

describe("who can add an expense", () => {
  const workspace = { status: "active" as const, role: "member" as const };
  const group = { status: "active" as const };
  const me = { user_id: "u1", role: "member" as const, status: "active" as const };

  it("lets an active participant who isn't a Viewer add one", () => {
    expect(whyCantAddExpense(workspace, group, [me], "u1")).toBeNull();
    expect(whyCantAddExpense({ ...workspace, role: "owner" }, group, [me], "u1")).toBeNull();
  });

  it("explains each refusal", () => {
    expect(whyCantAddExpense({ ...workspace, status: "archived" }, group, [me], "u1")).toBe(
      "This workspace is archived, so expenses can't be added.",
    );
    expect(whyCantAddExpense(workspace, { status: "archived" }, [me], "u1")).toBe(
      "This group is archived, so expenses can't be added.",
    );
    expect(whyCantAddExpense({ ...workspace, role: "viewer" }, group, [me], "u1")).toBe(
      "Viewers can see expenses but can't add them.",
    );
    expect(whyCantAddExpense(workspace, group, [{ ...me, role: "viewer" }], "u1")).toBe(
      "Viewers can see expenses but can't add them.",
    );
    expect(whyCantAddExpense(workspace, group, [me], "u2")).toBe(
      "Only people in this group can add expenses to it.",
    );
    expect(whyCantAddExpense(workspace, group, [{ ...me, status: "left" }], "u1")).toBe(
      "Only people in this group can add expenses to it.",
    );
    expect(whyCantAddExpense(workspace, group, [me], null)).toBe(
      "Only people in this group can add expenses to it.",
    );
  });
});

describe("expense text rules", () => {
  it("checks a one-line title by characters", () => {
    expect(expenseTitleError("  Dinner ", 120)).toBeUndefined();
    expect(expenseTitleError("", 120)).toBe("Enter a title.");
    expect(expenseTitleError("a\u200Db", 120)).toBeUndefined();
    expect(expenseTitleError("a\u2066b", 120)).toBe("Use one line, without hidden characters.");
  });

  it("allows line breaks in notes but no other control characters", () => {
    expect(expenseNotesError("", 1000)).toBeUndefined();
    expect(expenseNotesError("one\r\ntwo", 1000)).toBeUndefined();
    expect(expenseNotesError("bell\u0007", 1000)).toBe("Remove hidden or control characters.");
    expect(expenseNotesError("x".repeat(11), 10)).toBe("Use at most 10 characters.");
  });
});
