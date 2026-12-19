import {
  addParticipant,
  leaveGroup,
  listParticipants,
  removeParticipant,
} from "../src/api/participants";

const mockAuthorized = jest.fn();
jest.mock("../src/auth/session", () => ({
  session: { authorized: (...args: unknown[]) => mockAuthorized(...args) },
}));

const person = (user_id: string, status: string) => ({
  user_id,
  display_name: user_id,
  role: "member",
  status,
  joined_at: "2026-12-18T00:00:00Z",
});

afterEach(() => mockAuthorized.mockReset());

describe("participants API", () => {
  it("lists only active participants", async () => {
    mockAuthorized.mockResolvedValue({
      items: [person("u1", "active"), person("u2", "left"), person("u3", "removed")],
      next_offset: null,
    });
    const found = await listParticipants("w1", "g1");
    expect(found.map((p) => p.user_id)).toEqual(["u1"]);
    expect(mockAuthorized.mock.calls[0][0]).toBe("/workspaces/w1/groups/g1/participants");
  });

  it("adds someone by user_id", async () => {
    mockAuthorized.mockResolvedValue(person("u2", "active"));
    await addParticipant("w1", "g1", "u2");
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/groups/g1/participants", {
      method: "POST",
      body: { user_id: "u2" },
    });
  });

  it("encodes every id in the remove path", async () => {
    mockAuthorized.mockResolvedValue(undefined);
    await removeParticipant("w/1", "g?1", "u#2");
    expect(mockAuthorized).toHaveBeenCalledWith(
      "/workspaces/w%2F1/groups/g%3F1/participants/u%232",
      { method: "DELETE" },
    );
  });

  it("leaves through the group's leave path", async () => {
    mockAuthorized.mockResolvedValue(undefined);
    await leaveGroup("w1", "g/1");
    expect(mockAuthorized).toHaveBeenCalledWith("/workspaces/w1/groups/g%2F1/leave", {
      method: "POST",
    });
  });
});
