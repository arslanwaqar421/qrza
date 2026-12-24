import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton } from "react-native";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { RecurringExpense } from "../src/api/recurring";
import type { Role } from "../src/api/workspaces";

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
// A getter, because the API modules import the session before this file's consts run.
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

function item(extra: Partial<RecurringExpense> = {}): RecurringExpense {
  return {
    id: "r1",
    group_id: "g1",
    created_by: "u1",
    template: {
      title: "Rent",
      description: null,
      category_id: "c1",
      amount: { amount: "3000.00", currency: "PKR" },
      payers: [],
      split: { method: "equal", participants: [] },
    },
    rule: "monthly",
    interval: 1,
    start_date: "2099-01-01",
    end_date: null,
    next_occurrence: "2099-01-01",
    status: "active",
    skipped_dates: [],
    last_error_code: null,
    ...extra,
  };
}

type Setup = { items?: RecurringExpense[]; role?: Role; extra?: Handler };

function serve({ items = [item()], role = "member", extra }: Setup = {}) {
  mockApi.handler = (path, options) => {
    const answer = extra?.(path, options);
    if (answer !== undefined) return answer;
    if (options.method) return {};
    if (path === "/workspaces/w1") return { id: "w1", status: "active", role };
    if (path === "/workspaces/w1/groups/g1") return { id: "g1", status: "active" };
    if (path === "/workspaces/w1/groups/g1/participants") {
      return {
        data: [
          { user_id: "u1", display_name: "Ayesha", role: "member", status: "active" },
          { user_id: "u3", display_name: "Sana", role: "member", status: "active" },
        ],
        next_cursor: null,
      };
    }
    if (path === "/workspaces/w1/groups/g1/recurring-expenses") {
      return { data: items, next_cursor: null };
    }
    throw new Error(`unexpected GET ${path}`);
  };
}

const open = () => renderRouter("src/app", { initialUrl: "/workspaces/w1/groups/g1/recurring" });

const changes = () =>
  mockSession.authorized.mock.calls
    .filter((call) => call[1]?.method)
    .map((call) => [call[1]?.method, call[0], call[1]?.body]);

/** Answer the next confirmation by pressing its last button. */
function confirmNext() {
  return jest.spyOn(Alert, "alert").mockImplementation((_t, _m, buttons?: AlertButton[]) => {
    buttons?.[buttons.length - 1]?.onPress?.();
  });
}

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

const base = "/workspaces/w1/recurring-expenses/r1";

describe("the group's recurring expenses", () => {
  it("shows each item's details", async () => {
    serve({
      items: [
        item({
          end_date: "2099-12-01",
          skipped_dates: ["2099-02-01"],
          last_error_code: "something_new",
        }),
        item({
          id: "r2",
          created_by: "u9",
          rule: "once",
          status: "ended",
          next_occurrence: null,
        }),
      ],
    });
    await open();
    expect(await screen.findByText("Every month")).toBeTruthy();
    expect(screen.getAllByText("PKR 3,000.00")).toHaveLength(2);
    expect(screen.getAllByText("Next: 1 Jan 2099")).toHaveLength(1);
    expect(screen.getByText("Ends on 1 Dec 2099")).toBeTruthy();
    expect(screen.getByText("Skipping 1 Feb 2099")).toBeTruthy();
    expect(screen.getByText("Created by You")).toBeTruthy();
    expect(screen.getByText("Created by Former participant")).toBeTruthy();
    expect(screen.getByText("Active")).toBeTruthy();
    expect(screen.getByText("Ended")).toBeTruthy();
    expect(screen.getByText("Once")).toBeTruthy();
    expect(
      screen.getByText("The last attempt could not be added. Check its details."),
    ).toBeTruthy();
    expect(screen.queryByText(/something_new/)).toBeNull();
  });

  it("says when there are none", async () => {
    serve({ items: [] });
    await open();
    expect(await screen.findByText("No recurring or scheduled expenses yet.")).toBeTruthy();
  });

  it("offers a retry when the list can't be read", async () => {
    let fail = true;
    serve({
      extra: (path) => {
        if (path.endsWith("/recurring-expenses") && fail) {
          fail = false;
          throw new ApiError(503, "service_unavailable", null);
        }
        return undefined;
      },
    });
    await open();
    await fireEvent.press(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Every month")).toBeTruthy();
  });

  it("offers a Member nothing on someone else's item", async () => {
    serve({ items: [item({ created_by: "u3" })] });
    await open();
    expect(await screen.findByText("Created by Sana")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Pause Rent" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Delete Rent" })).toBeNull();
  });

  it("pauses without asking, then reads the list again", async () => {
    serve();
    await open();
    await fireEvent.press(await screen.findByRole("button", { name: "Pause Rent" }));
    expect(changes()).toEqual([["POST", `${base}/pause`, undefined]]);
    await waitFor(() =>
      expect(
        mockSession.authorized.mock.calls.filter((call) => call[0].endsWith("/recurring-expenses")),
      ).toHaveLength(2),
    );
  });

  it.each([
    ["Skip next Rent", ["POST", `${base}/skip`, { date: "2099-01-01" }]],
    ["Delete Rent", ["DELETE", base, undefined]],
  ])("asks before %s", async (name, sent) => {
    serve();
    await open();
    const ask = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    await fireEvent.press(await screen.findByRole("button", { name }));
    expect(ask).toHaveBeenCalled();
    expect(changes()).toEqual([]);

    confirmNext();
    await act(async () => {
      await fireEvent.press(screen.getByRole("button", { name }));
    });
    expect(changes()).toEqual([sent]);
  });

  it("warns before resuming a one-off whose date has passed", async () => {
    serve({ items: [item({ rule: "once", status: "paused", start_date: "2020-01-01" })] });
    await open();
    const ask = confirmNext();
    await act(async () => {
      await fireEvent.press(await screen.findByRole("button", { name: "Resume Rent" }));
    });
    expect(ask.mock.calls[0][1]).toContain("ends it without adding it");
    expect(changes()).toEqual([["POST", `${base}/resume`, undefined]]);
  });

  it("shows a refusal and reads the list again", async () => {
    serve({
      extra: (_path, options) => {
        if (options.method) throw new ApiError(409, "recurring_ended", "server words");
        return undefined;
      },
    });
    await open();
    await fireEvent.press(await screen.findByRole("button", { name: "Pause Rent" }));
    expect(await screen.findByText("This recurring expense has already ended.")).toBeTruthy();
    expect(screen.queryByText("server words")).toBeNull();
    await waitFor(() =>
      expect(
        mockSession.authorized.mock.calls.filter((call) => call[0].endsWith("/recurring-expenses")),
      ).toHaveLength(2),
    );
  });
});
