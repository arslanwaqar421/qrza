import { INBOX, notificationIdOf, targetFor, unreadText } from "../src/notifications/targets";

const W = "3f2504e0-4f89-41d3-9a0c-0305e82c3301";
const E = "6f9619ff-8b86-4d01-b42d-00cf4fc964ff";

describe("targetFor", () => {
  it("opens a payment, an expense or the workspace from ids", () => {
    expect(targetFor({ workspace_id: W, entity_type: "settlement", entity_id: E })).toEqual({
      pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
      params: { workspaceId: W, settlementId: E },
    });
    expect(targetFor({ workspace_id: W, entity_type: "expense", entity_id: E })).toEqual({
      pathname: "/workspaces/[workspaceId]/expenses/[expenseId]",
      params: { workspaceId: W, expenseId: E },
    });
    for (const entity_type of ["workspace", "ownership_transfer", "something_new", null]) {
      expect(targetFor({ workspace_id: W, entity_type, entity_id: E })).toEqual({
        pathname: "/workspaces/[workspaceId]",
        params: { workspaceId: W },
      });
    }
  });

  it("opens the group someone was added to", () => {
    expect(targetFor({ workspace_id: W, entity_type: "group", entity_id: E })).toEqual({
      pathname: "/workspaces/[workspaceId]/groups/[groupId]",
      params: { workspaceId: W, groupId: E },
    });
  });

  it("opens Settle up for payments made together, from the inbox and from a push", () => {
    const ref = { workspace_id: W, entity_type: "settlement", entity_id: E };
    const settle = { pathname: "/workspaces/[workspaceId]/settle", params: { workspaceId: W } };
    expect(targetFor({ ...ref, data: { count: 2 } })).toEqual(settle);
    expect(targetFor({ ...ref, count: "2" })).toEqual(settle);
    for (const one of [{ ...ref, data: { count: 1 } }, { ...ref, count: "x" }]) {
      expect(targetFor(one)).toMatchObject({ params: { settlementId: E } });
    }
  });

  it("goes to the inbox for anything without a usable workspace id", () => {
    expect(targetFor(null)).toBe(INBOX);
    expect(targetFor({})).toBe(INBOX);
    expect(targetFor({ workspace_id: "../admin", entity_type: "expense", entity_id: E })).toBe(INBOX);
    expect(targetFor({ workspace_id: 42 })).toBe(INBOX);
  });

  it("never puts an id that isn't a UUID into a route", () => {
    expect(targetFor({ workspace_id: W, entity_type: "expense", entity_id: "../../x" })).toEqual({
      pathname: "/workspaces/[workspaceId]",
      params: { workspaceId: W },
    });
  });
});

describe("notificationIdOf and unreadText", () => {
  it("reads only a UUID notification id", () => {
    expect(notificationIdOf({ notification_id: E })).toBe(E);
    expect(notificationIdOf({ notification_id: "x" })).toBeNull();
    expect(notificationIdOf(null)).toBeNull();
    expect(notificationIdOf("text")).toBeNull();
  });

  it("shows nothing at zero and 99+ past 99", () => {
    expect(unreadText(undefined)).toBeNull();
    expect(unreadText({ count: 0, more: false })).toBeNull();
    expect(unreadText({ count: 7, more: false })).toBe("7");
    expect(unreadText({ count: 99, more: true })).toBe("99+");
  });
});

describe("a recurring expense that failed", () => {
  const ref = (data: unknown) => ({ workspace_id: W, entity_type: null, entity_id: null, data });

  it("opens the group's recurring expenses", () => {
    expect(targetFor(ref({ group_id: E, recurring_expense_id: W }))).toEqual({
      pathname: "/workspaces/[workspaceId]/groups/[groupId]/recurring",
      params: { workspaceId: W, groupId: E },
    });
  });

  it.each([null, {}, { group_id: E }, { group_id: "../x", recurring_expense_id: W }])(
    "is as before for %p",
    (data) => {
      expect(targetFor(ref(data))).toEqual({
        pathname: "/workspaces/[workspaceId]",
        params: { workspaceId: W },
      });
    },
  );
});
