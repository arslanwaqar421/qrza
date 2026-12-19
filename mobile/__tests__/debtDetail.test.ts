import type { DebtDetail } from "../src/api/debts";
import type { Role } from "../src/api/workspaces";
import {
  changeLabel,
  debtHeadline,
  entryLabel,
  labelFor,
  writeOffState,
} from "../src/data/debtDetail";

const people = {
  owner: { id: "u1", display_name: "Ayesha" },
  sana: { id: "u3", display_name: "Sana" },
  bilal: { id: "u4", display_name: "Bilal" },
};

function debt(extra: Partial<DebtDetail> = {}): DebtDetail {
  return {
    id: "d1",
    group_id: "g1",
    expense_id: "e1",
    expense_title: "Dinner",
    debtor: people.sana,
    creditor: people.bilal,
    original: { amount: "500.00", currency: "PKR" },
    current: { amount: "500.00", currency: "PKR" },
    outstanding: { amount: "500.00", currency: "PKR" },
    status: "open",
    created_at: "2026-12-18T00:00:00Z",
    settled_at: null,
    entries: [],
    settlements: [],
    ...extra,
  };
}

const ws = (role: Role, status = "active") => ({ role, status });

describe("writeOffState", () => {
  it("lets the Owner write off a debt between others or one owed to them", () => {
    expect(writeOffState(ws("owner"), debt(), "u1")).toEqual({ kind: "allowed" });
    expect(writeOffState(ws("owner"), debt({ creditor: people.owner }), "u1")).toEqual({
      kind: "allowed",
    });
    expect(
      writeOffState(ws("owner"), debt({ status: "partially_settled" }), "u1", { status: "active" }),
    ).toEqual({ kind: "allowed" });
  });

  it("never offers it on a debt the Owner owes", () => {
    expect(writeOffState(ws("owner"), debt({ debtor: people.owner }), "u1")).toEqual({
      kind: "hidden",
    });
  });

  it.each<Role>(["admin", "member", "viewer"])("hides it from a %s", (role) => {
    expect(writeOffState(ws(role), debt(), "u1")).toEqual({ kind: "hidden" });
  });

  it("hides it when signed out, on a closed debt or with nothing owed", () => {
    expect(writeOffState(ws("owner"), debt(), null)).toEqual({ kind: "hidden" });
    for (const status of ["settled", "superseded", "written_off"] as const) {
      expect(writeOffState(ws("owner"), debt({ status }), "u1")).toEqual({ kind: "hidden" });
    }
    expect(
      writeOffState(ws("owner"), debt({ outstanding: { amount: "0.00", currency: "PKR" } }), "u1"),
    ).toEqual({ kind: "hidden" });
    expect(
      writeOffState(ws("owner"), debt({ outstanding: { amount: "oops", currency: "PKR" } }), "u1"),
    ).toEqual({ kind: "hidden" });
  });

  it("explains why not in an archived workspace or group, or with a pending payment", () => {
    expect(writeOffState(ws("owner", "archived"), debt(), "u1")).toMatchObject({
      kind: "blocked",
      reason: expect.stringContaining("workspace is archived"),
    });
    expect(writeOffState(ws("owner"), debt(), "u1", { status: "archived" })).toMatchObject({
      kind: "blocked",
      reason: expect.stringContaining("group is archived"),
    });
    const pending = debt({
      settlements: [
        {
          id: "s1",
          amount: "100.00",
          method: "cash",
          status: "pending",
          created_at: "2026-12-18T00:00:00Z",
        },
      ],
    });
    expect(writeOffState(ws("owner"), pending, "u1")).toMatchObject({
      kind: "blocked",
      reason: expect.stringContaining("waiting for an answer"),
    });
  });
});

describe("words", () => {
  it("names who owes whom from the signed-in side", () => {
    expect(debtHeadline(debt(), "u3")).toBe("You owe Bilal");
    expect(debtHeadline(debt(), "u4")).toBe("Sana owes you");
    expect(debtHeadline(debt(), "u1")).toBe("Sana owes Bilal");
    expect(debtHeadline(debt({ debtor: { id: "u9", display_name: null } }), "u1")).toBe(
      "Former member owes Bilal",
    );
  });

  it("labels ledger entries and payment steps", () => {
    expect(entryLabel({ entry_type: "origination" })).toBe("Debt created");
    expect(entryLabel({ entry_type: "write_off" })).toBe("Written off");
    expect(changeLabel({ from_status: null, to_status: "pending" })).toBe(
      "Recorded, waiting for confirmation",
    );
    expect(changeLabel({ from_status: null, to_status: "completed" })).toBe(
      "Recorded and completed",
    );
    expect(changeLabel({ from_status: "pending", to_status: "rejected" })).toBe("Rejected");
  });

  it("never picks up an inherited label for an unknown value", () => {
    expect(labelFor({ cash: "Cash" }, "cash", "Other")).toBe("Cash");
    expect(labelFor({ cash: "Cash" }, "constructor", "Other")).toBe("Other");
    expect(entryLabel({ entry_type: "toString" as never })).toBe("Change");
  });
});
