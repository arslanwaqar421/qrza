import { phoneError, toE164 } from "../src/data/phone";
import { actorName } from "../src/api/activity";
import { workspaceUnread } from "../src/api/profile";

describe("phone numbers", () => {
  it("takes out spaces and dashes and checks E.164", () => {
    expect(toE164(" +92 300-123 4567 ")).toBe("+923001234567");
    expect(toE164("   ")).toBeNull();
    expect(phoneError("")).toBeUndefined();
    expect(phoneError("+92 300 1234567")).toBeUndefined();
    expect(phoneError("03001234567")).toMatch(/country code/);
    expect(phoneError("+0123456789")).toMatch(/country code/);
    expect(phoneError("+92abc1234567")).toMatch(/country code/);
  });
});

describe("activity and unread labels", () => {
  it("names the actor", () => {
    expect(actorName({ actor: null }, "u1")).toBe("QRZA");
    expect(actorName({ actor: { id: "u1", display_name: "Ayesha" } }, "u1")).toBe("You");
    expect(actorName({ actor: { id: "u2", display_name: "Bilal" } }, "u1")).toBe("Bilal");
    expect(actorName({ actor: { id: "u2", display_name: null } }, "u1")).toBe("A former participant");
  });

  it("counts unread for a badge", () => {
    expect(workspaceUnread({ unread_count: 0, unread_more: false })).toBeNull();
    expect(workspaceUnread({ unread_count: 7, unread_more: false })).toBe("7");
    expect(workspaceUnread({ unread_count: 99, unread_more: true })).toBe("99+");
  });
});
