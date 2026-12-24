// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import { group, GROUP_ID } from "@/lib/client/__tests__/group-fixture";
import { GroupContext } from "@/lib/client/group";
import type { Settlement, Workspace } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { Settlements } from "../settlements";

vi.mock("@/lib/client/session", () => ({ useAccount: () => ({ id: "me", display_name: "Arslan" }) }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const API = `/api/bff/workspaces/${WORKSPACE_ID}/settlements`;
const LIST = `GET ${API}?group_id=${GROUP_ID}&limit=100`;

function settlement(overrides: Partial<Settlement> = {}): Settlement {
  return {
    id: "s1",
    group_id: GROUP_ID,
    debt_id: "d1",
    expense_id: "e1",
    payer: { id: "u2", display_name: "Sana" },
    recipient: { id: "me", display_name: "Arslan" },
    recorded_by: "u2",
    amount: { amount: "500.00", currency: "PKR" },
    method: "easypaisa",
    note: null,
    status: "pending",
    policy_applied: "recipient_confirmation",
    created_at: "2026-12-18T10:00:00Z",
    completed_at: null,
    responded_at: null,
    response_note: null,
    ...overrides,
  };
}

function wrap(children: ReactNode, ws: Workspace = workspace(), oversight = false) {
  return (
    <WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>
      <GroupContext.Provider value={{ group: group(), oversight, readQuery: oversight ? "?oversight=true" : "", reload: vi.fn() }}>
        {children}
      </GroupContext.Provider>
    </WorkspaceContext.Provider>
  );
}

const page =
  (data: Settlement[], next_cursor: string | null = null) =>
  () =>
    Response.json({ data, next_cursor });

describe("group payments", () => {
  it("lists payments and lets the recipient confirm one", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let confirmed = false;
    const calls = stubFetch({
      [LIST]: () => page([settlement({ status: confirmed ? "completed" : "pending" })])(),
      [`POST ${API}/s1/confirm`]: () => {
        confirmed = true;
        return Response.json(settlement({ status: "completed" }));
      },
    });
    const onChanged = vi.fn();
    render(wrap(<Settlements onChanged={onChanged} />));
    const row = (await screen.findByText(/Sana paid You by Easypaisa/)).closest("tr")!;
    expect(within(row).getByText("PKR 500.00")).toBeTruthy();
    expect(within(row).getByRole("link", { name: "the expense" }).getAttribute("href")).toBe(
      `/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/e1`,
    );
    expect(within(row).queryByRole("button", { name: "Cancel" })).toBeNull();
    await userEvent.setup().click(within(row).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Completed")).toBeTruthy();
    expect(onChanged).toHaveBeenCalledTimes(1);
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toBeUndefined();
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
  });

  it("rejects with an optional note, and does nothing when the prompt is dismissed", async () => {
    const prompt = vi.spyOn(window, "prompt").mockReturnValueOnce(null).mockReturnValueOnce("  Not received ");
    const calls = stubFetch({
      [LIST]: page([settlement()]),
      [`POST ${API}/s1/reject`]: () => Response.json(settlement({ status: "rejected" })),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reject" }));
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("POST"))).toBe(true));
    expect(prompt).toHaveBeenCalledTimes(2);
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ note: "Not received" });
  });

  it("shortens a long reject note by characters, never inside an emoji, after saying so", async () => {
    const long = `${"a".repeat(499)}😀tail`;
    vi.spyOn(window, "prompt").mockReturnValue(long);
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const calls = stubFetch({
      [LIST]: page([settlement()]),
      [`POST ${API}/s1/reject`]: () => Response.json(settlement({ status: "rejected" })),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Reject" }));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(confirm.mock.calls[0][0]).toMatch(/only the first 500 will be sent/);
    expect(calls.some((c) => c.key.startsWith("POST"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("POST"))).toBe(true));
    const note = (calls.find((c) => c.key.startsWith("POST"))?.body as { note: string }).note;
    expect(note).toBe(`${"a".repeat(499)}😀`);
    expect(Array.from(note)).toHaveLength(500);
  });

  it("lets the person who recorded a pending payment cancel it, and shows an API refusal", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    stubFetch({
      [LIST]: page([settlement({ payer: { id: "me", display_name: "Arslan" }, recipient: { id: "u2", display_name: "Sana" }, recorded_by: "me" })]),
      [`POST ${API}/s1/cancel`]: () => Response.json({ code: "settlement_not_pending" }, { status: 409 }),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("This payment has already been answered or cancelled.")).toBeTruthy();
  });

  it("reloads the list after a refused action, so stale buttons go away", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let lists = 0;
    const onChanged = vi.fn();
    stubFetch({
      [LIST]: () => {
        lists += 1;
        // Meanwhile Sana cancelled it.
        return page([settlement({ status: lists === 1 ? "pending" : "cancelled" })])();
      },
      [`POST ${API}/s1/confirm`]: () => Response.json({ code: "settlement_not_pending" }, { status: 409 }),
    });
    render(wrap(<Settlements onChanged={onChanged} />));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("This payment has already been answered or cancelled.")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull());
    expect(lists).toBe(2);
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("offers no actions to a Viewer, through oversight, or on an answered payment", async () => {
    stubFetch({ [LIST]: page([settlement()]) });
    render(wrap(<Settlements onChanged={vi.fn()} />, workspace({ role: "viewer" })));
    await screen.findByText(/Sana paid You/);
    expect(screen.queryByRole("button", { name: /^(Confirm|Reject|Cancel)$/ })).toBeNull();
    cleanup();

    stubFetch({ [`${LIST}&oversight=true`]: page([settlement()]) });
    render(wrap(<Settlements onChanged={vi.fn()} />, workspace({ role: "admin" }), true));
    const link = await screen.findByRole("link", { name: "the expense" });
    expect(link.getAttribute("href")).toBe(`/workspaces/${WORKSPACE_ID}/groups/${GROUP_ID}/expenses/e1?view=oversight`);
    expect(screen.queryByRole("button", { name: /^(Confirm|Reject|Cancel)$/ })).toBeNull();
    cleanup();

    stubFetch({ [LIST]: page([settlement({ status: "rejected", response_note: "Wrong amount" })]) });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    expect(await screen.findByText("(Wrong amount)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^(Confirm|Reject|Cancel)$/ })).toBeNull();
  });
  it("shows older payments a page at a time", async () => {
    stubFetch({
      [LIST]: page([settlement()], "c1"),
      [`${LIST}&cursor=c1`]: page([settlement({ id: "s2", note: "Older one" })]),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    await screen.findByText(/Sana paid You/);
    await userEvent.setup().click(screen.getByRole("button", { name: "Show more" }));
    expect(await screen.findByText("(Older one)")).toBeTruthy();
    expect(screen.getAllByRole("row")).toHaveLength(3);
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });
});

const FILE_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const PNG = () => new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], "p.png", { type: "image/png" });

function proof(fileId: string, by = "me") {
  return { file_id: fileId, content_type: "image/png", size_bytes: 2048, attached_by: by, attached_at: "2026-12-18T11:00:00Z" };
}

/** The list, one settlement's detail (as `current()` says), and an intercepted upload relay. */
function proofRoutes(
  current: () => Settlement & { attachments: unknown[] },
  extra: Record<string, (init: RequestInit) => Response> = {},
  rows: Settlement[] = [settlement()],
  upload: () => Response = () => Response.json({ file_id: FILE_ID }, { status: 201 }),
) {
  const calls = stubFetch({
    [LIST]: page(rows),
    [`GET ${API}/s1`]: () => Response.json(current()),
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

describe("payment proofs", () => {
  it("reads the payment only when Proofs is opened, then shows thumbnails", async () => {
    const { calls } = proofRoutes(() => ({ ...settlement(), attachments: [proof(FILE_ID, "u2")] }));
    render(wrap(<Settlements onChanged={vi.fn()} />));
    const toggle = await screen.findByRole("button", { name: "Proofs" });
    expect(calls.some((c) => c.key === `GET ${API}/s1`)).toBe(false);
    await userEvent.setup().click(toggle);
    const image = await screen.findByRole("img", { name: "Proof 1" });
    expect(image.getAttribute("src")).toBe(`/api/files/${WORKSPACE_ID}/${FILE_ID}`);
    expect(image.closest("a")?.getAttribute("target")).toBe("_blank");
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    // Closing hides them again.
    await userEvent.setup().click(screen.getByRole("button", { name: "Proofs" }));
    expect(screen.queryByRole("img", { name: "Proof 1" })).toBeNull();
  });

  it("asks for the oversight view when the group is read through oversight", async () => {
    const calls = stubFetch({
      [`GET ${API}?group_id=${GROUP_ID}&limit=100&oversight=true`]: page([settlement()]),
      [`GET ${API}/s1?oversight=true`]: () => Response.json({ ...settlement(), attachments: [proof(FILE_ID)] }),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />, workspace({ role: "owner" }), true));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Proofs" }));
    const image = await screen.findByRole("img", { name: "Proof 1" });
    expect(image.getAttribute("src")).toBe(`/api/files/${WORKSPACE_ID}/${FILE_ID}?oversight=true`);
    expect(calls.some((c) => c.key === `GET ${API}/s1?oversight=true`)).toBe(true);
    expect(screen.queryByRole("button", { name: "Add proof" })).toBeNull();
  });

  it("uploads with purpose settlement_proof, attaches and reloads", async () => {
    let attached = false;
    const { calls, uploads } = proofRoutes(
      () => ({ ...settlement(), attachments: attached ? [proof(FILE_ID)] : [] }),
      {
        [`POST ${API}/s1/attachments`]: () => {
          attached = true;
          return Response.json(proof(FILE_ID), { status: 201 });
        },
      },
    );
    render(wrap(<Settlements onChanged={vi.fn()} />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Proofs" }));
    await screen.findByRole("button", { name: "Add proof" });
    await user.upload(screen.getByTestId("receipt-input"), PNG());
    expect(await screen.findByRole("img", { name: "Proof 1" })).toBeTruthy();
    expect(uploads[0].get("purpose")).toBe("settlement_proof");
    expect(uploads[0].get("workspace_id")).toBe(WORKSPACE_ID);
    expect(calls.find((c) => c.key.startsWith("POST"))?.body).toEqual({ file_id: FILE_ID });
  });

  it("retries on 409 file_not_ready", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let tries = 0;
      proofRoutes(() => ({ ...settlement(), attachments: tries > 1 ? [proof(FILE_ID)] : [] }), {
        [`POST ${API}/s1/attachments`]: () => {
          tries += 1;
          return tries === 1
            ? Response.json({ code: "file_not_ready" }, { status: 409 })
            : Response.json(proof(FILE_ID), { status: 201 });
        },
      });
      render(wrap(<Settlements onChanged={vi.fn()} />));
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      await user.click(await screen.findByRole("button", { name: "Proofs" }));
      await screen.findByRole("button", { name: "Add proof" });
      await user.upload(screen.getByTestId("receipt-input"), PNG());
      await vi.advanceTimersByTimeAsync(1500);
      expect(await screen.findByRole("img", { name: "Proof 1" })).toBeTruthy();
      expect(tries).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("offers Add proof only to the payer or recipient, for a pending or completed payment with room", async () => {
    const open = async (detail: Partial<Settlement> & { attachments?: unknown[] }, ws = workspace()) => {
      proofRoutes(() => ({ ...settlement(), attachments: [], ...detail }));
      render(wrap(<Settlements onChanged={vi.fn()} />, ws));
      await userEvent.setup().click(await screen.findByRole("button", { name: "Proofs" }));
      await screen.findByText("None yet.");
      const offered = screen.queryByRole("button", { name: "Add proof" }) !== null;
      cleanup();
      return offered;
    };
    // I am the recipient.
    expect(await open({})).toBe(true);
    // I am the payer.
    expect(await open({ payer: { id: "me", display_name: "Arslan" }, recipient: { id: "u2", display_name: "Sana" } })).toBe(true);
    expect(await open({ status: "completed" })).toBe(true);
    // Neither of the two.
    expect(await open({ payer: { id: "u2", display_name: "Sana" }, recipient: { id: "u3", display_name: "Bilal" } })).toBe(false);
    expect(await open({ status: "rejected" })).toBe(false);
    expect(await open({ status: "cancelled" })).toBe(false);
    expect(await open({}, workspace({ role: "viewer" }))).toBe(false);
  });

  it("hides Add proof at 3 proofs and in an archived group", async () => {
    proofRoutes(() => ({ ...settlement(), attachments: ["a", "b", "c"].map((id) => proof(`${id}${FILE_ID.slice(1)}`)) }));
    render(wrap(<Settlements onChanged={vi.fn()} />));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Proofs" }));
    expect(await screen.findAllByRole("img", { name: /^Proof/ })).toHaveLength(3);
    expect(screen.queryByRole("button", { name: "Add proof" })).toBeNull();
    cleanup();

    proofRoutes(() => ({ ...settlement(), attachments: [] }));
    render(
      <WorkspaceContext.Provider value={{ workspace: workspace(), reload: vi.fn() }}>
        <GroupContext.Provider value={{ group: group({ status: "archived" }), oversight: false, readQuery: "", reload: vi.fn() }}>
          <Settlements onChanged={vi.fn()} />
        </GroupContext.Provider>
      </WorkspaceContext.Provider>,
    );
    await userEvent.setup().click(await screen.findByRole("button", { name: "Proofs" }));
    await screen.findByText("None yet.");
    expect(screen.queryByRole("button", { name: "Add proof" })).toBeNull();
  });

  it.each([
    ["settlement_closed", "This payment was rejected or cancelled, so proofs can't be added."],
    ["attachment_limit_reached", "No more files can be attached here: the limit is reached."],
    ["group_archived", "The group is archived, so nothing in it can be changed."],
    ["forbidden", "You don't have permission to do that."],
    ["storage_quota_exceeded", "This workspace has used up its file storage."],
    ["rate_limited", "Too many attempts. Wait a minute and try again."],
  ])("shows the API's %s refusal", async (code, text) => {
    proofRoutes(() => ({ ...settlement(), attachments: [] }), {
      [`POST ${API}/s1/attachments`]: () => Response.json({ code }, { status: 409 }),
    });
    render(wrap(<Settlements onChanged={vi.fn()} />));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Proofs" }));
    await screen.findByRole("button", { name: "Add proof" });
    await user.upload(screen.getByTestId("receipt-input"), PNG());
    expect((await screen.findByRole("alert")).textContent).toBe(text);
  });

  it("refuses a wrong file type before uploading", async () => {
    const { uploads } = proofRoutes(() => ({ ...settlement(), attachments: [] }));
    render(wrap(<Settlements onChanged={vi.fn()} />));
    const user = userEvent.setup({ applyAccept: false });
    await user.click(await screen.findByRole("button", { name: "Proofs" }));
    await screen.findByRole("button", { name: "Add proof" });
    await user.upload(screen.getByTestId("receipt-input"), new File(["%PDF"], "r.pdf", { type: "application/pdf" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Only JPEG, PNG or WEBP pictures can be attached.");
    expect(uploads).toHaveLength(0);
  });
});
