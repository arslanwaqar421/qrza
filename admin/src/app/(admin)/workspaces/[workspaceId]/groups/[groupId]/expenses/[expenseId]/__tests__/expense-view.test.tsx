// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { dialogs } from "@/lib/client/dialogs";
import { GroupContext } from "@/lib/client/group";
import type { Attachment, Expense, Group, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { ExpenseView } from "../expense-view";

const EXPENSE_ID = "3b8f2c4d-5e6a-4b7c-8d9e-0f1a2b3c4d5e";
let expenseId = EXPENSE_ID;
vi.mock("next/navigation", () => ({ useParams: () => ({ expenseId }) }));
vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  expenseId = EXPENSE_ID;
  vi.restoreAllMocks();
});

const API = `/api/bff/workspaces/${WORKSPACE_ID}`;
const PEOPLE = {
  data: [
    { user_id: "me", display_name: "Arslan", role: "manager", status: "active", joined_at: "2026-12-01T00:00:00Z" },
    { user_id: "u2", display_name: "Sana", role: "member", status: "left", joined_at: "2026-12-01T00:00:00Z" },
  ],
  next_cursor: null,
};

function expense(overrides: Partial<Expense> = {}): Expense {
  return {
    id: EXPENSE_ID,
    group_id: GROUP_ID,
    status: "active",
    title: "Dinner",
    amount: { amount: "3000.00", currency: "PKR" },
    category: { id: "c1", name: "Food" },
    expense_date: "2026-12-17",
    split_method: "percentage",
    revision_no: 2,
    version: 2,
    created_by: { id: "me", display_name: "Arslan" },
    my_share: "1800.00",
    my_net: "1200.00",
    created_at: "2026-12-17T10:00:00Z",
    updated_at: "2026-12-17T11:00:00Z",
    description: null,
    payers: [{ user_id: "me", amount: "3000.00" }],
    splits: [
      { user_id: "me", share: "1800.00", amount: null, percent: "60.0000", shares: null },
      { user_id: "u2", share: "1200.00", amount: null, percent: "40.0000", shares: null },
    ],
    debts: [
      { id: "d1", debtor_id: "u2", creditor_id: "me", original: "1200.00", outstanding: "1200.00", status: "open" },
    ],
    has_completed_settlements: false,
    attachments: [],
    ...overrides,
  };
}

const HISTORY = {
  items: [
    {
      revision_no: 1,
      kind: "original",
      title: "Dinner",
      description: null,
      amount: { amount: "2500.00", currency: "PKR" },
      category_id: "c1",
      expense_date: "2026-12-17",
      split_method: "equal",
      reason: null,
      created_by: { id: "me", display_name: "Arslan" },
      created_at: "2026-12-17T10:00:00Z",
      payers: [],
      splits: [],
    },
    {
      revision_no: 2,
      kind: "edit",
      title: "Dinner",
      description: null,
      amount: { amount: "3000.00", currency: "PKR" },
      category_id: "c1",
      expense_date: "2026-12-17",
      split_method: "percentage",
      reason: "Forgot the tip",
      created_by: { id: "me", display_name: "Arslan" },
      created_at: "2026-12-17T11:00:00Z",
      payers: [],
      splits: [],
    },
  ],
};

function wrap(children: ReactNode, ws: Workspace = workspace(), oversight = false, g: Group = group()) {
  return (
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: g, oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}>
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

function routes(data: Expense = expense(), query = "") {
  return {
    [`GET ${API}/expenses/${EXPENSE_ID}${query}`]: () => Response.json(data),
    [`GET ${API}/expenses/${EXPENSE_ID}/history${query}`]: () => Response.json(HISTORY),
    [`GET ${API}/expenses/${EXPENSE_ID}/comments${query}`]: () => Response.json({ data: [], next_cursor: null }),
    [`GET ${API}/groups/${GROUP_ID}/participants${query ? `${query}&` : "?"}limit=100`]: () => Response.json(PEOPLE),
  };
}

describe("expense view", () => {
  it("shows who paid, each share, the debts and the history", async () => {
    stubFetch(routes());
    render(wrap(<ExpenseView />));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.getByText("By percentage")).toBeTruthy();
    expect(await screen.findByText("Sana owes Arslan")).toBeTruthy();
    expect(screen.getByText("(40%)")).toBeTruthy();
    // The date is the viewer's local one: "2026-12-17" from UTC-11 to UTC+12.
    const day = new Date("2026-12-17T11:00:00Z").toLocaleDateString("en-CA");
    expect(day).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(await screen.findByText(`Edited by Arslan on ${day}: PKR 3,000.00`, { exact: false })).toBeTruthy();
    expect(screen.getByText("(Forgot the tip)")).toBeTruthy();
  });

  it("shows shares and percentages without the API's trailing zeros", async () => {
    stubFetch(
      routes(
        expense({
          split_method: "shares",
          splits: [
            { user_id: "me", share: "2000.00", amount: null, percent: null, shares: "2.0000" },
            { user_id: "u2", share: "1000.00", amount: null, percent: null, shares: "1.0000" },
          ],
        }),
      ),
    );
    render(wrap(<ExpenseView />));
    expect(await screen.findByText("(2 shares)")).toBeTruthy();
    expect(screen.getByText("(1 share)")).toBeTruthy();
    cleanup();

    stubFetch(
      routes(
        expense({
          splits: [
            { user_id: "me", share: "2625.00", amount: null, percent: "87.5000", shares: null },
            { user_id: "u2", share: "375.00", amount: null, percent: "12.5000", shares: null },
          ],
        }),
      ),
    );
    render(wrap(<ExpenseView />));
    expect(await screen.findByText("(12.5%)")).toBeTruthy();
    expect(screen.getByText("(87.5%)")).toBeTruthy();
  });

  it("reverses with the reason and the ETag it was read at", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let reversed = false;
    const calls = stubFetch({
      ...routes(),
      [`GET ${API}/expenses/${EXPENSE_ID}`]: () =>
        Response.json(reversed ? expense({ status: "reversed", revision_no: 3 }) : expense()),
      [`POST ${API}/expenses/${EXPENSE_ID}/reverse`]: (init) => {
        reversed = new Headers(init.headers).get("If-Match") === '"2"';
        return Response.json(expense({ status: "reversed", revision_no: 3 }));
      },
    });
    render(wrap(<ExpenseView />));
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Why reverse it?"), "Paid twice");
    await user.click(screen.getByRole("button", { name: "Reverse expense" }));
    await screen.findByText("(reversed)");
    expect(reversed).toBe(true);
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ reason: "Paid twice" });
    expect(screen.queryByRole("form", { name: "Reverse expense" })).toBeNull();
  });

  it("asks for a reason when only spaces were typed, without calling the API", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch(routes());
    render(wrap(<ExpenseView />));
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Why reverse it?"), "   ");
    await user.click(screen.getByRole("button", { name: "Reverse expense" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Give a reason.");
    expect(confirm).not.toHaveBeenCalled();
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });

  it("offers no reversal through oversight, to another member, or once money has moved", async () => {
    stubFetch(routes(expense(), "?oversight=true"));
    render(wrap(<ExpenseView />, workspace({ role: "admin" }), true));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.queryByRole("form", { name: "Reverse expense" })).toBeNull();
    cleanup();

    stubFetch(routes(expense({ created_by: { id: "u2", display_name: "Sana" } })));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.queryByRole("form", { name: "Reverse expense" })).toBeNull();
    cleanup();

    stubFetch(routes(expense({ has_completed_settlements: true })));
    render(wrap(<ExpenseView />));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.queryByRole("form", { name: "Reverse expense" })).toBeNull();
  });

  it("lets an Admin reverse someone else's expense", async () => {
    stubFetch(routes(expense({ created_by: { id: "u2", display_name: "Sana" } })));
    render(wrap(<ExpenseView />, workspace({ role: "admin" })));
    expect(await screen.findByRole("form", { name: "Reverse expense" })).toBeTruthy();
  });

  it("links to the edit page only for someone who may change the expense", async () => {
    const editHref = `/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/${EXPENSE_ID}/edit`;
    stubFetch(routes());
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    const link = await screen.findByRole("link", { name: "Edit expense" });
    expect(link.getAttribute("href")).toBe(editHref);
    cleanup();

    stubFetch(routes(expense({ created_by: { id: "u2", display_name: "Sana" } })));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    await screen.findByRole("heading", { name: "Dinner" });
    expect(screen.queryByRole("link", { name: "Edit expense" })).toBeNull();
    cleanup();

    stubFetch(routes(expense({ created_by: { id: "u2", display_name: "Sana" } })));
    render(wrap(<ExpenseView />, workspace({ role: "admin" })));
    expect((await screen.findByRole("link", { name: "Edit expense" })).getAttribute("href")).toBe(editHref);
  });

  it("doesn't show an expense of another group under this one", async () => {
    stubFetch(routes(expense({ group_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" })));
    render(wrap(<ExpenseView />));
    expect(await screen.findByText("That expense doesn't exist.")).toBeTruthy();
  });

  it("refuses an id that isn't a UUID without calling the API", async () => {
    expenseId = "../members";
    const calls = stubFetch({});
    render(wrap(<ExpenseView />));
    expect(screen.getByText("That expense doesn't exist.")).toBeTruthy();
    await waitFor(() => expect(calls).toEqual([]));
  });
});

const FILE_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const FILE_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const NEW_FILE = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";

function receipt(file_id: string, attached_by: string, size_bytes = 340 * 1024): Attachment {
  return { file_id, content_type: "image/jpeg", size_bytes, attached_by, attached_at: "2026-12-17T12:00:00Z" };
}

const PNG_FILE = () => new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], "r.png", { type: "image/png" });

/**
 * Receipt routes: the expense (as `current()` says, so it can change after a
 * write), plus an intercepted upload relay, which stubFetch cannot parse (FormData).
 */
function receiptRoutes(
  current: () => Expense,
  extra: Record<string, (init: RequestInit) => Response> = {},
  upload: () => Response = () => Response.json({ file_id: NEW_FILE }, { status: 201 }),
) {
  const calls = stubFetch({
    ...routes(),
    [`GET ${API}/expenses/${EXPENSE_ID}`]: () => Response.json(current()),
    ...extra,
  });
  const inner = globalThis.fetch;
  const uploads: FormData[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    if (String(input) === "/api/files/upload") {
      uploads.push(init.body as FormData);
      return upload();
    }
    return inner(input, init);
  }) as typeof fetch;
  return { calls, uploads };
}

describe("receipts", () => {
  it("lists thumbnails through /api/files, with the size and who attached each", async () => {
    stubFetch(routes(expense({ attachments: [receipt(FILE_A, "me"), receipt(FILE_B, "u2", 2.1 * 1024 * 1024)] })));
    render(wrap(<ExpenseView />));
    const images = await screen.findAllByRole("img", { name: /^Receipt/ });
    expect(images.map((i) => i.getAttribute("src"))).toEqual([
      `/api/files/${WORKSPACE_ID}/${FILE_A}`,
      `/api/files/${WORKSPACE_ID}/${FILE_B}`,
    ]);
    const link = images[0].closest("a")!;
    expect(link.getAttribute("href")).toBe(`/api/files/${WORKSPACE_ID}/${FILE_A}`);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    expect(screen.getByText(/^340 KB, added by/)).toBeTruthy();
    expect(await screen.findByText("2.1 MB, added by Sana")).toBeTruthy();
  });

  it("passes oversight=true on in oversight views, and offers no changes there", async () => {
    stubFetch(routes(expense({ attachments: [receipt(FILE_A, "me")] }), "?oversight=true"));
    render(wrap(<ExpenseView />, workspace({ role: "admin" }), true));
    const image = await screen.findByRole("img", { name: "Receipt 1" });
    expect(image.getAttribute("src")).toBe(`/api/files/${WORKSPACE_ID}/${FILE_A}?oversight=true`);
    expect(screen.queryByRole("button", { name: "Add receipt" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
  });

  it("shows a placeholder when the file can't be loaded", async () => {
    stubFetch(routes(expense({ attachments: [receipt(FILE_A, "me")] })));
    render(wrap(<ExpenseView />));
    fireEvent.error(await screen.findByRole("img", { name: "Receipt 1" }));
    expect(await screen.findByLabelText("Receipt 1 is not available")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Receipt 1" })).toBeNull();
  });

  it("uploads, attaches through the BFF and reloads the list", async () => {
    let attached = false;
    const { calls, uploads } = receiptRoutes(
      () => expense({ attachments: attached ? [receipt(NEW_FILE, "me")] : [] }),
      {
        [`POST ${API}/expenses/${EXPENSE_ID}/attachments`]: () => {
          attached = true;
          return Response.json(receipt(NEW_FILE, "me"), { status: 201 });
        },
      },
    );
    render(wrap(<ExpenseView />));
    const user = userEvent.setup();
    await screen.findByRole("button", { name: "Add receipt" });
    await user.upload(screen.getByTestId("receipt-input"), PNG_FILE());
    expect(await screen.findByRole("img", { name: "Receipt 1" })).toBeTruthy();
    expect(uploads).toHaveLength(1);
    expect(uploads[0].get("purpose")).toBe("expense_receipt");
    expect(uploads[0].get("workspace_id")).toBe(WORKSPACE_ID);
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ file_id: NEW_FILE });
  });

  it("refuses a wrong type or an oversize file before uploading anything", async () => {
    const { calls, uploads } = receiptRoutes(() => expense());
    render(wrap(<ExpenseView />));
    const user = userEvent.setup({ applyAccept: false });
    await screen.findByRole("button", { name: "Add receipt" });
    await user.upload(screen.getByTestId("receipt-input"), new File(["%PDF"], "r.pdf", { type: "application/pdf" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Only JPEG, PNG or WEBP pictures can be added.");
    const big = new File(["x"], "big.png", { type: "image/png" });
    Object.defineProperty(big, "size", { value: 10 * 1024 * 1024 + 1 });
    await user.upload(screen.getByTestId("receipt-input"), big);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("That file is over 10 MB. Choose a smaller one."));
    expect(uploads).toHaveLength(0);
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
  });

  it.each([
    ["attachment_limit_reached", "No more files can be attached here: the limit is reached."],
    ["storage_quota_exceeded", "This workspace has used up its file storage."],
    ["already_attached", "That file is already attached."],
    ["expense_reversed", "This expense has already been reversed."],
    ["group_archived", "The group is archived, so nothing in it can be changed."],
    ["forbidden", "You don't have permission to do that."],
    ["rate_limited", "Too many attempts. Wait a minute and try again."],
  ])("shows the API's %s refusal", async (code, text) => {
    receiptRoutes(() => expense(), {
      [`POST ${API}/expenses/${EXPENSE_ID}/attachments`]: () => Response.json({ code }, { status: 409 }),
    });
    render(wrap(<ExpenseView />));
    await screen.findByRole("button", { name: "Add receipt" });
    await userEvent.setup().upload(screen.getByTestId("receipt-input"), PNG_FILE());
    expect((await screen.findByRole("alert")).textContent).toBe(text);
  });

  it("shows an upload refusal from the relay", async () => {
    receiptRoutes(() => expense(), {}, () => Response.json({ code: "storage_quota_exceeded" }, { status: 409 }));
    render(wrap(<ExpenseView />));
    await screen.findByRole("button", { name: "Add receipt" });
    await userEvent.setup().upload(screen.getByTestId("receipt-input"), PNG_FILE());
    expect((await screen.findByRole("alert")).textContent).toBe("This workspace has used up its file storage.");
  });

  it("offers Add receipt only to the creator or someone on the expense, never a Viewer", async () => {
    const sana = { created_by: { id: "u2", display_name: "Sana" } };
    // Someone on the expense (in the split, not the creator).
    stubFetch(routes(expense(sana)));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    expect(await screen.findByRole("button", { name: "Add receipt" })).toBeTruthy();
    cleanup();

    // The creator who is on neither side of the money.
    stubFetch(routes(expense({ payers: [], splits: [] })));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    expect(await screen.findByRole("button", { name: "Add receipt" })).toBeTruthy();
    cleanup();

    // Neither the creator nor on the expense.
    stubFetch(routes(expense({ ...sana, payers: [], splits: [] })));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    await screen.findByRole("heading", { name: "Receipts" });
    expect(screen.queryByRole("button", { name: "Add receipt" })).toBeNull();
    cleanup();

    stubFetch(routes());
    render(wrap(<ExpenseView />, workspace({ role: "viewer" })));
    await screen.findByRole("heading", { name: "Receipts" });
    expect(screen.queryByRole("button", { name: "Add receipt" })).toBeNull();
  });

  it("offers no Add receipt on a reversed expense, in an archived group or at 10 receipts", async () => {
    stubFetch(routes(expense({ status: "reversed" })));
    render(wrap(<ExpenseView />));
    await screen.findByRole("heading", { name: "Receipts" });
    expect(screen.queryByRole("button", { name: "Add receipt" })).toBeNull();
    cleanup();

    stubFetch(routes());
    render(wrap(<ExpenseView />, workspace(), false, group({ status: "archived" })));
    await screen.findByRole("heading", { name: "Receipts" });
    expect(screen.queryByRole("button", { name: "Add receipt" })).toBeNull();
    cleanup();

    const ten = Array.from({ length: 10 }, (_, i) => receipt(`f${i}`, "me"));
    stubFetch(routes(expense({ attachments: ten })));
    render(wrap(<ExpenseView />));
    await screen.findAllByRole("img", { name: /^Receipt/ });
    expect(screen.queryByRole("button", { name: "Add receipt" })).toBeNull();
    cleanup();

    stubFetch(routes(expense({ attachments: ten.slice(0, 9) })));
    render(wrap(<ExpenseView />));
    expect(await screen.findByRole("button", { name: "Add receipt" })).toBeTruthy();
  });

  it("removes a receipt after confirmation and takes it off the list", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let removed = false;
    const calls = stubFetch({
      ...routes(),
      [`GET ${API}/expenses/${EXPENSE_ID}`]: () =>
        Response.json(expense({ attachments: removed ? [] : [receipt(FILE_A, "me")] })),
      [`DELETE ${API}/expenses/${EXPENSE_ID}/attachments/${FILE_A}`]: () => {
        removed = true;
        return new Response(null, { status: 204 });
      },
    });
    render(wrap(<ExpenseView />));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Remove receipt 1" }));
    await waitFor(() => expect(screen.queryByRole("img", { name: "Receipt 1" })).toBeNull());
    expect(confirm).toHaveBeenCalled();
    expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(true);
    expect(screen.getByText("None yet.")).toBeTruthy();
  });

  it("does nothing when the confirmation is declined", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    const calls = stubFetch(routes(expense({ attachments: [receipt(FILE_A, "me")] })));
    render(wrap(<ExpenseView />));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Remove receipt 1" }));
    expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(false);
    expect(screen.getByRole("img", { name: "Receipt 1" })).toBeTruthy();
  });

  it("offers Remove to who attached it, Owners and Admins only", async () => {
    const mine = { attachments: [receipt(FILE_A, "me")] };
    const theirs = { attachments: [receipt(FILE_A, "u2")] };
    const remove = () => screen.queryByRole("button", { name: "Remove receipt 1" });

    stubFetch(routes(expense(mine)));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    await screen.findByRole("img", { name: "Receipt 1" });
    expect(remove()).toBeTruthy();
    cleanup();

    stubFetch(routes(expense(theirs)));
    render(wrap(<ExpenseView />, workspace({ role: "member" })));
    await screen.findByRole("img", { name: "Receipt 1" });
    expect(remove()).toBeNull();
    cleanup();

    for (const role of ["admin", "owner"] as const) {
      stubFetch(routes(expense(theirs)));
      render(wrap(<ExpenseView />, workspace({ role })));
      await screen.findByRole("img", { name: "Receipt 1" });
      expect(remove()).toBeTruthy();
      cleanup();
    }
  });
});
