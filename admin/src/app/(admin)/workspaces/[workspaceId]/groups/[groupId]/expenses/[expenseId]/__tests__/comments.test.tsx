// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group } from "@/lib/client/__tests__/group-fixture";
import { dialogs } from "@/lib/client/dialogs";
import { GroupContext } from "@/lib/client/group";
import type { Comment, Expense, Group, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { Comments } from "../comments";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const EXPENSE_ID = "3b8f2c4d-5e6a-4b7c-8d9e-0f1a2b3c4d5e";
const API = `/api/bff/workspaces/${WORKSPACE_ID}`;
const LIST = `GET ${API}/expenses/${EXPENSE_ID}/comments`;
const POST = `POST ${API}/expenses/${EXPENSE_ID}/comments`;

function comment(id: string, overrides: Partial<Comment> = {}): Comment {
  return {
    id,
    expense_id: EXPENSE_ID,
    parent_id: null,
    author: { id: "me", display_name: "Arslan" },
    body: `Body of ${id}`,
    deleted: false,
    created_at: "2026-12-18T10:00:00Z",
    edited_at: null,
    ...overrides,
  };
}

const SANA = { id: "u2", display_name: "Sana" };

function page(data: Comment[], next_cursor: string | null = null) {
  return () => Response.json({ data, next_cursor });
}

function show({
  status = "active",
  ws = workspace(),
  grp = group(),
  oversight = false,
}: { status?: Expense["status"]; ws?: Workspace; grp?: Group; oversight?: boolean } = {}) {
  render(
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider
        value={{ group: grp, oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}
      >
        <Comments expense={{ id: EXPENSE_ID, status } as Expense} />
      </GroupContext.Provider>
    </WorkspaceContext.Provider>,
  );
}

const button = (name: string) => screen.queryByRole("button", { name });

describe("expense comments", () => {
  it("lists comments with replies, edits, placeholders and further pages", async () => {
    stubFetch({
      [LIST]: page(
        [
          comment("c1", { author: SANA, body: "<b>first</b>\nsecond", edited_at: "2026-12-18T11:00:00Z" }),
          comment("c2", { author: null, body: null, deleted: true }),
          comment("c3", { author: { id: "u3", display_name: null } }),
          comment("c4", { parent_id: "c1" }),
        ],
        "next",
      ),
      [`${LIST}?cursor=next`]: page([comment("c5")]),
    });
    show();

    const body = await screen.findByText(/first/);
    // Rendered as text, line break kept.
    expect(body.textContent).toBe("<b>first</b>\nsecond");
    expect(screen.getByText("(edited)", { exact: false })).toBeTruthy();
    expect(screen.getByText("Unknown")).toBeTruthy();
    expect(screen.getByText("Comment deleted")).toBeTruthy();
    expect(screen.getByText("Body of c4").closest("ul")?.className).toContain("replies");
    // The reply and the deleted placeholder offer no Reply.
    expect(screen.getAllByRole("button", { name: "Reply" })).toHaveLength(2);

    await userEvent.setup().click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByText("Body of c5")).toBeTruthy();
    expect(button("Show more")).toBeNull();
  });

  it("posts a comment and a reply, then reads the list again", async () => {
    const items = [comment("c1", { author: SANA })];
    const calls = stubFetch({
      [LIST]: () => Response.json({ data: items, next_cursor: null }),
      [POST]: (init) => {
        const sent = JSON.parse(String(init.body));
        const made = comment(`c${items.length + 1}`, { body: sent.body, parent_id: sent.parent_id ?? null });
        items.push(made);
        return Response.json(made, { status: 201 });
      },
    });
    show();
    const user = userEvent.setup();
    await screen.findByText("Body of c1");

    const add = screen.getByRole("form", { name: "Add a comment" });
    const post = within(add).getByRole("button", { name: "Post comment" }) as HTMLButtonElement;
    const field = within(add).getByRole("textbox") as HTMLTextAreaElement;
    expect(post.disabled).toBe(true);
    await user.type(field, "   ");
    expect(post.disabled).toBe(true);
    await user.clear(field);
    await user.click(field);
    await user.paste("x".repeat(2001));
    expect(within(add).getByText("2001 / 2000")).toBeTruthy();
    expect(post.disabled).toBe(true);
    await user.clear(field);
    await user.type(field, " Paid in cash ");
    await user.click(post);
    expect(await screen.findByText("Paid in cash")).toBeTruthy();
    expect(field.value).toBe("");

    await user.click(screen.getAllByRole("button", { name: "Reply" })[0]);
    await user.type(within(screen.getByRole("form", { name: "Reply to Sana" })).getByRole("textbox"), "Thanks");
    await user.click(screen.getByRole("button", { name: "Post reply" }));
    expect(await screen.findByText("Thanks")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "Reply to Sana" })).toBeNull();

    expect(calls.filter((c) => c.key === POST).map((c) => c.body)).toEqual([
      { body: "Paid in cash" },
      { body: "Thanks", parent_id: "c1" },
    ]);
  });

  it("lets the author edit and delete their comment", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    let deleted = false;
    const calls = stubFetch({
      [LIST]: () =>
        Response.json({
          data: [deleted ? comment("c1", { author: null, body: null, deleted: true }) : comment("c1")],
          next_cursor: null,
        }),
      [`PATCH ${API}/comments/c1`]: () =>
        Response.json(comment("c1", { body: "Corrected", edited_at: "2026-12-18T11:00:00Z" })),
      [`DELETE ${API}/comments/c1`]: () => {
        deleted = true;
        return new Response(null, { status: 204 });
      },
    });
    show();
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const field = within(screen.getByRole("form", { name: "Edit comment" })).getByRole("textbox");
    await user.clear(field);
    await user.type(field, "Corrected");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Corrected")).toBeTruthy();
    expect(screen.getByText("(edited)", { exact: false })).toBeTruthy();
    expect(calls.find((c) => c.key.startsWith("PATCH"))?.body).toEqual({ body: "Corrected" });

    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(false);
    confirm.mockResolvedValue(true);
    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Comment deleted")).toBeTruthy();
  });

  it("offers no Edit or Delete on someone else's comment", async () => {
    stubFetch({ [LIST]: page([comment("c1", { author: SANA })]) });
    show();
    await screen.findByText("Body of c1");
    expect(button("Reply")).toBeTruthy();
    expect(button("Edit")).toBeNull();
    expect(button("Delete")).toBeNull();
  });

  it.each([
    ["a reversed expense", { status: "reversed" as const }, true],
    ["a Viewer", { ws: workspace({ role: "viewer" }) }, true],
    ["an archived group", { grp: group({ status: "archived" }) }, false],
    ["an archived workspace", { ws: workspace({ status: "archived" }) }, false],
    ["oversight", { oversight: true }, false],
  ])("takes no new text for %s", async (_, props, deletes) => {
    const query = "oversight" in props ? "?oversight=true" : "";
    stubFetch({ [`${LIST}${query}`]: page([comment("c1")]) });
    show(props);
    await screen.findByText("Body of c1");
    expect(screen.queryByRole("form")).toBeNull();
    expect(button("Reply")).toBeNull();
    expect(button("Edit")).toBeNull();
    expect(button("Delete") !== null).toBe(deletes);
  });

  it("shows a refusal and keeps what was typed", async () => {
    stubFetch({
      [LIST]: page([]),
      [POST]: () => Response.json({ code: "expense_reversed" }, { status: 409 }),
    });
    show();
    const user = userEvent.setup();
    const field = screen.getByRole("textbox") as HTMLTextAreaElement;
    await user.type(field, "Too late");
    await user.click(screen.getByRole("button", { name: "Post comment" }));
    expect((await screen.findByRole("alert")).textContent).toBe("This expense has already been reversed.");
    expect(field.value).toBe("Too late");
  });
});
