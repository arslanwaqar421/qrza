import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { AccessibilityInfo } from "react-native";

import { ApiError, NetworkError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { NotificationPreference } from "../src/api/notifications";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: "2026-12-01T00:00:00Z",
    last_active_workspace_id: null,
    onboarding_completed_at: "2026-12-18T00:00:00Z",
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

const PATH = "/me/notification-preferences";

function row(
  category: string,
  channels: Partial<NotificationPreference["channels"]> = {},
  mandatory = false,
): NotificationPreference {
  return {
    category,
    mandatory,
    channels: { in_app: true, push: true, email: false, ...channels },
  };
}

const matrix = (): NotificationPreference[] => [
  row("expense_added"),
  // One in-app switch is off, to prove it is sent back untouched.
  row("comment", { in_app: false }),
  row("invitation", { email: true }),
  row("security", { email: true }, true),
  row("ownership_transfer", { email: true }, true),
  row("receipt_ready"),
];

function serve(items = matrix()) {
  mockApi.handler = (path, options) => {
    if (path === PATH && !options.method) return { items };
    if (path === PATH && options.method === "PUT") {
      const body = options.body as { items: Pick<NotificationPreference, "category" | "channels">[] };
      return {
        items: body.items.map((sent) => ({
          ...sent,
          mandatory: items.find((r) => r.category === sent.category)?.mandatory ?? false,
        })),
      };
    }
    throw new Error(`unexpected ${options.method ?? "GET"} ${path}`);
  };
}

function puts() {
  return mockSession.authorized.mock.calls.filter(
    ([p, o]) => p === PATH && (o as RequestOptions | undefined)?.method === "PUT",
  );
}

const announce = jest.spyOn(AccessibilityInfo, "announceForAccessibility");

afterEach(() => {
  mockSession.authorized.mockClear();
  announce.mockClear();
});

const saveButton = () => screen.getByRole("button", { name: "Save" });
const toggle = (label: string) => screen.getByLabelText(label);

describe("notification settings", () => {
  it("opens from Account and shows the loaded values", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/account" });
    await fireEvent.press(await screen.findByRole("button", { name: "Notification settings" }));
    expect(await screen.findByLabelText("Expense added, push")).toBeTruthy();
    expect(toggle("Expense added, push").props.value).toBe(true);
    expect(toggle("Expense added, email").props.value).toBe(false);
    expect(toggle("Added to a group, email").props.value).toBe(true);
    expect(screen.getByText(/also have to be allowed for QRZA in this phone's settings/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save" }).props.accessibilityState.disabled).toBe(true);
  });

  it("shows mandatory rows as on and disabled, as the API says", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/notification-preferences" });
    await screen.findByLabelText("Security alert, push");
    for (const label of [
      "Security alert, push",
      "Security alert, email",
      "Ownership transfer, push",
      "Ownership transfer, email",
    ]) {
      expect(toggle(label).props.value).toBe(true);
      expect(toggle(label).props.disabled).toBe(true);
      expect(toggle(label).props.accessibilityState).toEqual({ checked: true, disabled: true });
    }
    expect(screen.getAllByText("Always on")).toHaveLength(2);
    expect(toggle("Expense added, push").props.disabled).toBe(false);
  });

  it("saves the full matrix with only the changed value, in_app untouched and no mandatory", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/notification-preferences" });
    await screen.findByLabelText("New comment, push");
    await fireEvent(toggle("New comment, push"), "valueChange", false);
    expect(saveButton().props.accessibilityState.disabled).toBe(false);
    await fireEvent.press(saveButton());
    expect(await screen.findByText("Notification settings saved")).toBeTruthy();
    expect(announce).toHaveBeenCalledWith("Notification settings saved");
    const expected = matrix().map(({ category, channels }) => ({ category, channels }));
    expected[1] = { category: "comment", channels: { in_app: false, push: false, email: false } };
    expect(puts()).toHaveLength(1);
    expect((puts()[0][1] as RequestOptions).body).toEqual({ items: expected });
    // The saved values are now the baseline: nothing differs, so Save is off again.
    expect(saveButton().props.accessibilityState.disabled).toBe(true);
  });

  it("sends one request for a double press, and locks the switches while saving", async () => {
    serve();
    let release: (value: unknown) => void = () => {};
    const inner = mockApi.handler;
    mockApi.handler = (path, options) =>
      options.method === "PUT"
        ? new Promise((resolve) => {
            release = () => resolve(inner(path, options));
          })
        : inner(path, options);
    await renderRouter("src/app", { initialUrl: "/notification-preferences" });
    await screen.findByLabelText("Expense added, email");
    await fireEvent(toggle("Expense added, email"), "valueChange", true);
    await fireEvent.press(saveButton());
    await fireEvent.press(saveButton());
    expect(puts()).toHaveLength(1);
    expect(toggle("Expense added, email").props.disabled).toBe(true);
    await act(async () => release(undefined));
    await screen.findByText("Notification settings saved");
    expect(puts()).toHaveLength(1);
  });

  it("keeps the choices and shows the message when saving fails, then can save again", async () => {
    serve();
    const inner = mockApi.handler;
    let fail = true;
    mockApi.handler = (path, options) => {
      if (options.method === "PUT" && fail) throw new NetworkError();
      return inner(path, options);
    };
    await renderRouter("src/app", { initialUrl: "/notification-preferences" });
    await screen.findByLabelText("Expense added, email");
    await fireEvent(toggle("Expense added, email"), "valueChange", true);
    await fireEvent.press(saveButton());
    const alert = await screen.findByRole("alert");
    expect(announce).toHaveBeenCalledWith(alert.props.children);
    expect(toggle("Expense added, email").props.value).toBe(true);
    expect(saveButton().props.accessibilityState.disabled).toBe(false);
    fail = false;
    await fireEvent.press(saveButton());
    expect(await screen.findByText("Notification settings saved")).toBeTruthy();
    expect(puts()).toHaveLength(2);
  });

  it("retries a failed load", async () => {
    mockApi.handler = () => {
      throw new ApiError(500, "internal_error", "boom");
    };
    await renderRouter("src/app", { initialUrl: "/notification-preferences" });
    const retry = await screen.findByRole("button", { name: "Try again" });
    serve();
    await fireEvent.press(retry);
    expect(await screen.findByLabelText("Expense added, push")).toBeTruthy();
  });

  it("shows a category the app doesn't know with a readable name, and sends it back", async () => {
    serve();
    await renderRouter("src/app", { initialUrl: "/notification-preferences" });
    await screen.findByLabelText("Receipt ready, push");
    expect(screen.getByText("Receipt ready")).toBeTruthy();
    await fireEvent(toggle("Receipt ready, push"), "valueChange", false);
    await fireEvent.press(saveButton());
    await waitFor(() => expect(puts()).toHaveLength(1));
    const sent = (puts()[0][1] as RequestOptions).body as {
      items: { category: string; channels: { push: boolean } }[];
    };
    expect(sent.items.find((item) => item.category === "receipt_ready")?.channels.push).toBe(false);
    expect(sent.items).toHaveLength(6);
  });
});
