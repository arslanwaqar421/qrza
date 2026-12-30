import { describe, expect, it } from "vitest";

import { notificationHref, unreadText } from "../notifications";
import { WORKSPACE_ID } from "./fixtures";
import { GROUP_ID } from "./group-fixture";

const ENTITY = "9b2f4c1d-3e5a-4b6c-8d7e-0f1a2b3c4d5e";
const WS = `/workspaces/${WORKSPACE_ID}`;

function ref(overrides: Partial<Parameters<typeof notificationHref>[0]> = {}) {
  return {
    workspace_id: WORKSPACE_ID,
    category: "expense_added",
    entity_type: null,
    entity_id: null,
    data: {},
    ...overrides,
  };
}

describe("notificationHref", () => {
  it("opens the group's recurring expenses for one that failed", () => {
    const group = `${WS}/groups/${GROUP_ID}`;
    expect(notificationHref(ref({ data: { group_id: GROUP_ID, recurring_expense_id: ENTITY } }))).toBe(
      `${group}/recurring`,
    );
    expect(notificationHref(ref({ data: { group_id: GROUP_ID, recurring_expense_id: "../x" } }))).toBe(group);
  });

  it("opens an expense inside its group", () => {
    expect(notificationHref(ref({ entity_type: "expense", entity_id: ENTITY, data: { group_id: GROUP_ID } }))).toBe(
      `${WS}/groups/${GROUP_ID}/expenses/${ENTITY}`,
    );
  });

  it("opens the group's payments for a payment, and the group for anything else in it", () => {
    expect(notificationHref(ref({ entity_type: "settlement", entity_id: ENTITY, data: { group_id: GROUP_ID } }))).toBe(
      `${WS}/groups/${GROUP_ID}/payments`,
    );
    expect(notificationHref(ref({ data: { group_id: GROUP_ID } }))).toBe(`${WS}/groups/${GROUP_ID}`);
  });

  it("opens home, where payments made together are confirmed together", () => {
    const data = { group_id: GROUP_ID, count: 2 };
    const asked = { category: "settlement_pending", entity_type: "settlement", entity_id: ENTITY };
    expect(notificationHref(ref({ ...asked, data }))).toBe(WS);
    expect(notificationHref(ref({ ...asked, category: "settlement_confirmed", data }))).toBe(
      `${WS}/groups/${GROUP_ID}/payments`,
    );
  });

  it("opens the group someone was added to", () => {
    const added = { category: "invitation", entity_type: "group", entity_id: GROUP_ID };
    expect(notificationHref(ref({ ...added, data: { group_id: GROUP_ID } }))).toBe(`${WS}/groups/${GROUP_ID}`);
  });

  it("opens the workspace when there is no group", () => {
    expect(notificationHref(ref({ entity_type: "ownership_transfer", entity_id: ENTITY }))).toBe(WS);
  });

  it("has no target without a workspace", () => {
    expect(notificationHref(ref({ workspace_id: null }))).toBeNull();
  });

  it("never puts anything but a UUID into the path", () => {
    expect(notificationHref(ref({ workspace_id: "../me" }))).toBeNull();
    expect(notificationHref(ref({ data: { group_id: "x/../../y" } }))).toBe(WS);
    expect(notificationHref(ref({ data: { group_id: 7 } }))).toBe(WS);
    expect(
      notificationHref(ref({ entity_type: "expense", entity_id: "https://evil.example", data: { group_id: GROUP_ID } })),
    ).toBe(`${WS}/groups/${GROUP_ID}`);
  });
});

describe("unreadText", () => {
  it.each([
    [undefined, null],
    [{ count: 0, more: false }, null],
    [{ count: 5, more: false }, "5"],
    [{ count: 99, more: true }, "99+"],
  ])("%j shows %j", (count, text) => {
    expect(unreadText(count)).toBe(text);
  });
});
