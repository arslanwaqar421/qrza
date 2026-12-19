import { describe, expect, it } from "vitest";

import { actorName, auditQuery, NO_FILTERS, startOfLocalDay } from "../audit";

const ID = "6f1c2b9e-1d4a-4c39-9d8e-2a6b5c4d3e21";

describe("audit helpers", () => {
  it("names the system, a person and someone no longer visible", () => {
    expect(actorName({ actor: null })).toBe("QRZA");
    expect(actorName({ actor: { id: ID, display_name: "Ayesha" } })).toBe("Ayesha");
    expect(actorName({ actor: { id: ID, display_name: null } })).toBe("A former member");
  });

  it("turns local days into timestamps, the end one exclusive", () => {
    expect(startOfLocalDay("2026-12-18")).toBe(new Date(2026, 11, 18).toISOString());
    expect(startOfLocalDay("2026-12-31", true)).toBe(new Date(2027, 0, 1).toISOString());
    expect(startOfLocalDay("18/12/2026")).toBeNull();
    expect(startOfLocalDay("")).toBeNull();
  });

  it("builds the query from valid filters only", () => {
    expect(auditQuery(NO_FILTERS, 0)).toBe("limit=50&offset=0");
    const query = new URLSearchParams(
      auditQuery({ actor_id: ID, action: "expense.edited", group_id: ID, from: "2026-12-01", to: "2026-12-18" }, 50),
    );
    expect(query.get("actor_id")).toBe(ID);
    expect(query.get("action")).toBe("expense.edited");
    expect(query.get("group_id")).toBe(ID);
    expect(query.get("from")).toBe(new Date(2026, 11, 1).toISOString());
    expect(query.get("to")).toBe(new Date(2026, 11, 19).toISOString());
    expect(query.get("offset")).toBe("50");
    const junk = new URLSearchParams(
      auditQuery({ actor_id: "x&y", action: "DROP TABLE", group_id: "../", from: "x", to: "y" }, 0),
    );
    expect([...junk.keys()]).toEqual(["limit", "offset"]);
  });
});
