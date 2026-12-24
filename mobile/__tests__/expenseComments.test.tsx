import { act, fireEvent, renderRouter, screen } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import type { Comment } from "../src/api/comments";
import type { Expense } from "../src/api/expenses";
import type { Group } from "../src/api/groups";
import type { RequestOptions } from "../src/api/http";
import type { Workspace } from "../src/api/workspaces";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: null,
    last_active_workspace_id: null,
  },
};
const mockSession = {
  getState: () => mockState,
  subscribe: () => () => {},
  onSignOut: () => () => {},
  restore: jest.fn(async () => {}),
  refreshUser: jest.fn(async () => {}),
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

const workspace: Workspace = {
  id: "w1",
  type: "organization",
  name: "Flat 4B",
  description: null,
  base_currency: "PKR",
  settlement_policy: "automatic",
  status: "active",
  archived_at: null,
  version: 1,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
  role: "member",
  currency_locked: false,
};
const trip: Group = {
  id: "g1",
  name: "Hunza trip",
  description: null,
  status: "active",
  created_by: "u1",
  archived_at: null,
  version: 1,
  created_at: "2026-12-18T00:00:00Z",
  updated_at: "2026-12-18T00:00:00Z",
  is_manager: false,
};
const person = (user_id: string, display_name: string) => ({
  user_id,
  display_name,
  role: "member" as const,
  status: "active" as const,
  joined_at: "2026-12-18T00:00:00Z",
});

function expenseWith(extra: Partial<Expense> = {}): Expense {
  return {
    id: "e1",
    group_id: "g1",
    status: "active",
    title: "Dinner",
    amount: { amount: "1500.00", currency: "PKR" },
    category: { id: "c1", name: "Food" },
    expense_date: "2026-12-17",
    split_method: "equal",
    revision_no: 1,
    version: 1,
    created_by: { id: "u1", display_name: "Ayesha" },
    my_share: "750.00",
    my_net: "750.00",
    created_at: "2026-12-17T10:00:00Z",
    updated_at: "2026-12-17T10:00:00Z",
    description: null,
    payers: [{ user_id: "u1", amount: "1500.00" }],
    splits: [
      { user_id: "u1", share: "750.00" },
      { user_id: "u3", share: "750.00" },
    ],
    debts: [],
    has_completed_settlements: false,
    attachments: [],
    ...extra,
  };
}

const comment = (id: string, extra: Partial<Comment> = {}): Comment => ({
  id,
  expense_id: "e1",
  parent_id: null,
  author: { id: "u3", display_name: "Sana" },
  body: `Body ${id}`,
  deleted: false,
  created_at: "2026-12-17T11:00:00Z",
  edited_at: null,
  ...extra,
});

function serve(expense: Expense, thread: Comment[], extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (!options.method) {
      if (path === "/workspaces/w1") return workspace;
      if (path === "/workspaces/w1/groups/g1") return trip;
      if (path === "/workspaces/w1/groups/g1/participants") {
        return { data: [person("u1", "Ayesha"), person("u3", "Sana")], next_cursor: null };
      }
      if (path === "/workspaces/w1/expenses/e1") return expense;
      if (path === "/workspaces/w1/expenses/e1/history") return { items: [] };
      if (path === "/workspaces/w1/expenses/e1/comments") {
        return { data: thread, next_cursor: null };
      }
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

const url = "/workspaces/w1/groups/g1/expenses/e1";

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("comments on an expense", () => {
  it("shows an empty thread", async () => {
    serve(expenseWith(), []);
    await renderRouter("src/app", { initialUrl: url });
    expect(await screen.findByText("No comments yet.")).toBeTruthy();
  });

  it("shows a deleted placeholder and an indented reply", async () => {
    serve(expenseWith(), [
      comment("c1"),
      comment("c2", { parent_id: "c1", author: { id: "u1", display_name: "Ayesha" }, edited_at: "2026-12-17T12:00:00Z" }),
      comment("c3", { deleted: true, author: null, body: null }),
    ]);
    await renderRouter("src/app", { initialUrl: url });
    expect(await screen.findByText("Body c1")).toBeTruthy();
    expect(screen.getByText("Comment deleted")).toBeTruthy();
    expect(screen.getByLabelText("Reply comment")).toBeTruthy();
    expect(screen.getByText(/You · .* \(edited\)/)).toBeTruthy();
    // Only the live top-level comment offers Reply.
    expect(screen.getAllByRole("button", { name: "Reply" })).toHaveLength(1);
  });

  it("appends a posted comment and clears the input", async () => {
    serve(expenseWith(), [], (path, options) => {
      if (options.method === "POST" && path === "/workspaces/w1/expenses/e1/comments") {
        return comment("c9", {
          author: { id: "u1", display_name: "Ayesha" },
          body: (options.body as { body: string }).body,
        });
      }
      return undefined;
    });
    await renderRouter("src/app", { initialUrl: url });
    await screen.findByText("No comments yet.");
    await fireEvent.changeText(screen.getByLabelText("Add a comment"), "  Thanks!  ");
    await fireEvent.press(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Thanks!")).toBeTruthy();
    expect(mockSession.authorized).toHaveBeenCalledWith("/workspaces/w1/expenses/e1/comments", {
      method: "POST",
      body: { body: "Thanks!" },
    });
    expect(screen.getByLabelText("Add a comment").props.value).toBe("");
  });

  it("disables Send for an empty body", async () => {
    serve(expenseWith(), []);
    await renderRouter("src/app", { initialUrl: url });
    await screen.findByText("No comments yet.");
    expect(screen.getByRole("button", { name: "Send" }).props.accessibilityState.disabled).toBe(
      true,
    );
  });

  it("offers Edit and Delete only on my own comments, and deletes after confirming", async () => {
    serve(
      expenseWith(),
      [comment("c1"), comment("c2", { author: { id: "u1", display_name: "Ayesha" } })],
      (path, options) => {
        if (options.method === "DELETE" && path === "/workspaces/w1/comments/c2") return null;
        return undefined;
      },
    );
    const alert = jest.spyOn(Alert, "alert");
    await renderRouter("src/app", { initialUrl: url });
    await screen.findByText("Body c2");
    expect(screen.getAllByRole("button", { name: "Edit" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Delete" })).toHaveLength(1);
    await fireEvent.press(screen.getByRole("button", { name: "Delete" }));
    const buttons = alert.mock.calls[0][2] as AlertButton[];
    await act(async () => {
      await buttons.find((b) => b.style === "destructive")?.onPress?.();
    });
    expect(await screen.findByText("Comment deleted")).toBeTruthy();
    expect(screen.queryByText("Body c2")).toBeNull();
  });

  it("hides the composer on a reversed expense and says why", async () => {
    serve(expenseWith({ status: "reversed" }), [
      comment("c2", { author: { id: "u1", display_name: "Ayesha" } }),
    ]);
    await renderRouter("src/app", { initialUrl: url });
    expect(
      await screen.findByText("This expense has been reversed, so it can't take new comments."),
    ).toBeTruthy();
    expect(screen.queryByLabelText("Add a comment")).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.getByRole("button", { name: "Delete" })).toBeTruthy();
  });
});
