import {
  canChangeComment,
  COMMENT_BODY_MAX,
  deleteComment,
  editComment,
  listComments,
  postComment,
  whyCantComment,
} from "../src/api/comments";

const mockAuthorized = jest.fn();
jest.mock("../src/auth/session", () => ({
  session: { authorized: (...args: unknown[]) => mockAuthorized(...args) },
}));

beforeEach(() => mockAuthorized.mockReset().mockResolvedValue(undefined));

describe("comment requests", () => {
  it("lists a page, with the cursor when there is one", async () => {
    await listComments("w1", "e1", {});
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/expenses/e1/comments", {
      query: { limit: 50 },
      signal: undefined,
    });
    const signal = new AbortController().signal;
    await listComments("w1", "e1", { cursor: "abc", limit: 20 }, signal);
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/expenses/e1/comments", {
      query: { limit: 20, cursor: "abc" },
      signal,
    });
  });

  it("posts, edits and deletes", async () => {
    await postComment("w1", "e1", { body: "Hi", parent_id: "c1" });
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/expenses/e1/comments", {
      method: "POST",
      body: { body: "Hi", parent_id: "c1" },
    });
    await editComment("w1", "c1", "Hello");
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/comments/c1", {
      method: "PATCH",
      body: { body: "Hello" },
    });
    await deleteComment("w1", "c1");
    expect(mockAuthorized).toHaveBeenLastCalledWith("/workspaces/w1/comments/c1", {
      method: "DELETE",
    });
  });

  it("limits a body to 2000 characters", () => {
    expect(COMMENT_BODY_MAX).toBe(2000);
  });
});

const expense = {
  status: "active" as const,
  created_by: { id: "u1", display_name: "Ayesha" },
  payers: [{ user_id: "u2", amount: "10.00" }],
  splits: [{ user_id: "u3", share: "10.00" }],
};
const workspace = { status: "active" as const, role: "member" as const };
const group = { status: "active" as const };
const people = (role: "member" | "viewer" = "member") => [
  { user_id: "u1", role, status: "active" as const },
  { user_id: "u2", role: "member" as const, status: "active" as const },
];

describe("whyCantComment", () => {
  it("allows the creator, a payer and someone in the split", () => {
    for (const me of ["u1", "u2", "u3"]) {
      expect(whyCantComment(expense, me, workspace, group, people())).toBeNull();
    }
  });

  it("explains each refusal", () => {
    expect(
      whyCantComment({ ...expense, status: "reversed" }, "u1", workspace, group, people()),
    ).toBe("This expense has been reversed, so it can't take new comments.");
    expect(
      whyCantComment(expense, "u1", workspace, { status: "archived" }, people()),
    ).toMatch(/group is archived/);
    expect(
      whyCantComment(expense, "u1", { ...workspace, status: "archived" }, group, people()),
    ).toMatch(/workspace is archived/);
    expect(
      whyCantComment(expense, "u1", { ...workspace, role: "viewer" }, group, people()),
    ).toMatch(/Viewers/);
    expect(whyCantComment(expense, "u1", workspace, group, people("viewer"))).toMatch(/Viewers/);
    expect(whyCantComment(expense, "u9", workspace, group, people())).toMatch(/on this expense/);
    expect(whyCantComment(expense, null, workspace, group, people())).toMatch(/on this expense/);
  });
});

describe("canChangeComment", () => {
  const mine = { author: { id: "u1", display_name: "Ayesha" }, deleted: false };
  const active = { status: "active" as const };

  it("offers edit and delete on my own live comment", () => {
    expect(canChangeComment(mine, "u1", active, active, active)).toEqual({
      edit: true,
      delete: true,
    });
  });

  it("offers nothing on someone else's or a deleted comment", () => {
    expect(canChangeComment(mine, "u2", active, active, active)).toEqual({
      edit: false,
      delete: false,
    });
    expect(
      canChangeComment({ author: null, deleted: true }, "u1", active, active, active),
    ).toEqual({ edit: false, delete: false });
  });

  it("keeps delete but not edit on a reversed expense", () => {
    expect(canChangeComment(mine, "u1", { status: "reversed" }, active, active)).toEqual({
      edit: false,
      delete: true,
    });
  });

  it("offers nothing in an archived group or workspace", () => {
    const archived = { status: "archived" as const };
    expect(canChangeComment(mine, "u1", active, active, archived)).toEqual({
      edit: false,
      delete: false,
    });
    expect(canChangeComment(mine, "u1", active, archived, active)).toEqual({
      edit: false,
      delete: false,
    });
  });
});
