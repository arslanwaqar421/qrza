import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";

import type { AuditEvent } from "../src/api/audit";
import { NetworkError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { Role, Workspace } from "../src/api/workspaces";
import { formatMoment } from "../src/data/dates";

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
jest.mock("../src/auth/session", () => ({ session: mockSession }));

const LOG = "/workspaces/w1/audit-events";
const WHEN = "2026-12-20T09:30:00Z";

function workspaceAs(role: Role, extra: Partial<Workspace> = {}): Workspace {
  return {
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
    role,
    currency_locked: false,
    ...extra,
  };
}

function event(id: string, extra: Partial<AuditEvent> = {}): AuditEvent {
  return {
    id,
    actor: { id: "u2", display_name: "Bilal" },
    actor_type: "user",
    action: "expense.added",
    entity_type: "expense",
    entity_id: "e1",
    group_id: null,
    summary: `Event ${id}`,
    before: null,
    after: null,
    created_at: WHEN,
    ...extra,
  };
}

const page = (data: AuditEvent[], next_cursor: string | null = null) => ({ data, next_cursor });

const members = {
  data: [
    { id: "u1", display_name: "Ayesha", role: "owner", status: "active", joined_at: WHEN },
    { id: "u2", display_name: "Bilal", role: "admin", status: "active", joined_at: WHEN },
  ],
  next_cursor: null,
};
const groups = { data: [{ id: "g1", name: "Trip", status: "active" }], next_cursor: null };

function serve(workspace: Workspace, log: Handler, extra?: Handler) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (path === "/workspaces/w1") return workspace;
    if (path === "/workspaces/w1/members") return members;
    if (path === "/workspaces/w1/groups") return groups;
    if (path === LOG) return log(path, options);
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

const logQueries = () =>
  mockSession.authorized.mock.calls
    .filter(([path]) => path === LOG)
    .map(([, options]) => options?.query);

const open = () => renderRouter("src/app", { initialUrl: "/workspaces/w1/audit" });

async function openFilters() {
  await fireEvent.press(await screen.findByRole("button", { name: /^Filters/ }));
}

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

describe("who can read", () => {
  it.each<[Role, Workspace["status"]]>([
    ["owner", "active"],
    ["admin", "archived"],
  ])("shows the log to the %s of an %s workspace", async (role, status) => {
    serve(workspaceAs(role, { status }), () => page([event("a")]));
    await open();
    expect(await screen.findByText("Event a")).toBeTruthy();
    expect(screen.getByText(/the groups you take part in/)).toBeTruthy();
  });

  it.each<Role>(["member", "viewer"])("tells a %s without asking for it", async (role) => {
    serve(workspaceAs(role), () => page([]));
    await open();
    expect(
      await screen.findByText("Only the workspace Owner and Admins can read the audit log."),
    ).toBeTruthy();
    expect(logQueries()).toHaveLength(0);
  });

  it("has a button on the workspace home for Owners and Admins only", async () => {
    const home = (path: string) =>
      path === "/workspaces/w1/dashboard" ? Promise.reject(new NetworkError()) : undefined;
    serve(workspaceAs("admin", { status: "archived" }), () => page([]), home);
    const view = await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    await fireEvent.press(await screen.findByRole("button", { name: "Audit log" }));
    await waitFor(() => expect(screen).toHavePathname("/workspaces/w1/audit"));
    await view.unmount();

    serve(workspaceAs("member"), () => page([]), home);
    await renderRouter("src/app", { initialUrl: "/workspaces/w1" });
    expect(await screen.findByRole("button", { name: "Members" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Audit log" })).toBeNull();
  });
});

describe("events", () => {
  it("says who did each one, when, and in which group", async () => {
    serve(workspaceAs("owner"), () =>
      page([
        event("a", { actor: null, actor_type: "system" }),
        event("b", { actor: { id: "u1", display_name: "Ayesha" }, group_id: "g1" }),
        event("c", { actor: { id: "u9", display_name: null }, group_id: "g9" }),
        event("d"),
      ]),
    );
    await open();
    const when = formatMoment(WHEN);
    expect(await screen.findByText(`QRZA · ${when}`)).toBeTruthy();
    expect(screen.getByText(`You · ${when} · Trip`)).toBeTruthy();
    expect(screen.getByText(`A former member · ${when} · a group`)).toBeTruthy();
    expect(screen.getByText(`Bilal · ${when}`)).toBeTruthy();
  });

  it("shows what changed only when asked", async () => {
    serve(workspaceAs("owner"), () =>
      page([
        event("a", { before: { role: "member" }, after: { role: "admin", tags: ["x"] } }),
        event("b"),
      ]),
    );
    await open();
    const control = await screen.findByRole("button", { name: "What changed" });
    expect(control.props.accessibilityState).toMatchObject({ expanded: false });
    expect(screen.queryByText("Before")).toBeNull();
    await fireEvent.press(control);
    expect(
      screen.getByRole("button", { name: "What changed" }).props.accessibilityState,
    ).toMatchObject({ expanded: true });
    expect(screen.getByText("role: member")).toBeTruthy();
    expect(screen.getByText('role: admin\ntags: ["x"]')).toBeTruthy();
  });

  it("appends older pages without repeats, keeping what's shown when one fails", async () => {
    let fail = true;
    serve(workspaceAs("owner"), (_path, options) => {
      if (!options.query?.cursor) return page([event("a"), event("b")], "c1");
      if (fail) {
        fail = false;
        throw new NetworkError();
      }
      return page([event("b"), event("c")]);
    });
    await open();
    await fireEvent.press(await screen.findByRole("button", { name: "Show older" }));
    expect(
      await screen.findByText("Can't reach QRZA. Check your connection and try again."),
    ).toBeTruthy();
    expect(screen.getByText("Event a")).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Show older" }));
    expect(await screen.findByText("Event c")).toBeTruthy();
    expect(screen.getAllByText("Event b")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Show older" })).toBeNull();
    expect(logQueries()[2]).toEqual({ limit: 50, cursor: "c1" });
  });

  it("can retry a first page that failed", async () => {
    let fail = true;
    serve(workspaceAs("owner"), () => {
      if (fail) {
        fail = false;
        throw new NetworkError();
      }
      return page([event("a")]);
    });
    await open();
    await fireEvent.press(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Event a")).toBeTruthy();
  });
});

describe("filters", () => {
  it("starts closed, applies what was chosen and clears it again", async () => {
    serve(workspaceAs("owner"), (_path, options) =>
      options.query?.entity_type ? page([]) : page([event("a")], "c1"),
    );
    await open();
    expect(await screen.findByText("Event a")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Apply" })).toBeNull();
    await openFilters();
    await fireEvent.press(await screen.findByRole("radio", { name: "Bilal" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Payments" }));
    await fireEvent.press(screen.getByRole("radio", { name: "Trip" }));
    await fireEvent.changeText(screen.getByLabelText("From"), "2026-12-01");
    await fireEvent.changeText(screen.getByLabelText("To"), "2026-12-01");
    await fireEvent.press(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("No events match.")).toBeTruthy();
    expect(screen.queryByText("Event a")).toBeNull();
    expect(logQueries().at(-1)).toEqual({
      limit: 50,
      actor_id: "u2",
      entity_type: "settlement",
      group_id: "g1",
      from: new Date(2026, 11, 1).toISOString(),
      to: new Date(2026, 11, 2).toISOString(),
    });
    await fireEvent.press(screen.getByRole("button", { name: "Clear" }));
    expect(await screen.findByText("Event a")).toBeTruthy();
    expect(logQueries().at(-1)).toEqual({ limit: 50 });
    expect(screen.getByRole("radio", { name: "Anyone" }).props.accessibilityState.checked).toBe(
      true,
    );
    expect(screen.getByLabelText("From").props.value).toBe("");
  });

  it("never shows a page asked for under earlier filters", async () => {
    let answer: (value: unknown) => void = () => {};
    serve(workspaceAs("owner"), (_path, options) => {
      if (options.query?.cursor) return new Promise((resolve) => (answer = resolve));
      return options.query?.entity_type ? page([event("new")]) : page([event("a")], "c1");
    });
    await open();
    await fireEvent.press(await screen.findByRole("button", { name: "Show older" }));
    await openFilters();
    await fireEvent.press(screen.getByRole("radio", { name: "Debts" }));
    await fireEvent.press(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("Event new")).toBeTruthy();
    await act(async () => answer(page([event("stale")])));
    expect(screen.queryByText("Event stale")).toBeNull();
    expect(screen.queryByText("Event a")).toBeNull();
  });

  it.each([
    ["2026-13-01", "", "That date doesn't exist."],
    ["", "yesterday", "Enter the date as YYYY-MM-DD, like 2026-12-18."],
    ["2026-12-10", "2026-12-09", "The To date can't be before the From date."],
  ])("sends nothing for From %j and To %j", async (from, to, problem) => {
    serve(workspaceAs("owner"), () => page([event("a")]));
    await open();
    await openFilters();
    await fireEvent.changeText(screen.getByLabelText("From"), from);
    await fireEvent.changeText(screen.getByLabelText("To"), to);
    await fireEvent.press(screen.getByRole("button", { name: "Apply" }));
    expect(screen.getByText(problem)).toBeTruthy();
    expect(logQueries()).toHaveLength(1);
  });

  it("says when nothing has been recorded", async () => {
    serve(workspaceAs("owner"), () => page([]));
    await open();
    expect(await screen.findByText("Nothing has been recorded yet.")).toBeTruthy();
  });

  it.each([
    ["members", "Who", "Group"],
    ["groups", "Group", "Who"],
  ])("still loads when %s can't be read", async (list, missing, present) => {
    serve(
      workspaceAs("owner"),
      () => page([event("a", { group_id: "g1" })]),
      (path) => {
        if (path === `/workspaces/w1/${list}`) throw new NetworkError();
        return undefined;
      },
    );
    await open();
    expect(await screen.findByText("Event a")).toBeTruthy();
    await openFilters();
    expect(screen.queryByLabelText(missing)).toBeNull();
    expect(screen.getByLabelText(present)).toBeTruthy();
    expect(screen.getByLabelText("What")).toBeTruthy();
  });
});
