import { act, fireEvent, renderRouter, screen, waitFor } from "expo-router/testing-library";
import { Alert, type AlertButton, Linking } from "react-native";

import { ApiError, NetworkError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { DeviceSession } from "../src/api/sessions";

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

function device(overrides: Partial<DeviceSession>): DeviceSession {
  return {
    id: "s1",
    device_name: null,
    platform: null,
    user_agent: "okhttp/4.12.0",
    ip_address: null,
    city: null,
    country: null,
    created_at: "2026-12-01T09:00:00Z",
    last_used_at: "2026-12-20T09:00:00Z",
    current: false,
    ...overrides,
  };
}

const HERE = device({ id: "s1", current: true });
const PHONE = device({ id: "s2", user_agent: "QRZA/1 CFNetwork/1568 Darwin/24.0.0" });
const LAPTOP = device({ id: "s3", device_name: "Work laptop" });
const LIST = "/auth/sessions";
const PHONE_BUTTON = "Sign out QRZA app on iPhone or iPad";

function calls(method: string) {
  return mockSession.authorized.mock.calls.filter(([, o]) => (o?.method ?? "GET") === method);
}

/** Answer the list with `items`, and every DELETE with `remove`. */
function serve(items: DeviceSession[], remove: () => unknown = () => null) {
  mockApi.handler = (_path, options) => (options.method === "DELETE" ? remove() : { items });
}

async function open() {
  await renderRouter("src/app", { initialUrl: "/devices" });
}

/** Press a sign-out button and return the alert's buttons. */
async function ask(name: string): Promise<AlertButton[]> {
  const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
  await fireEvent.press(await screen.findByRole("button", { name }));
  return alert.mock.calls[0][2] as AlertButton[];
}

async function confirm(buttons: AlertButton[], times = 1) {
  await act(async () => {
    for (let i = 0; i < times; i += 1) buttons[1].onPress?.();
  });
}

afterEach(() => {
  jest.restoreAllMocks();
  mockSession.authorized.mockClear();
});

it("opens from the account screen", async () => {
  serve([HERE]);
  await renderRouter("src/app", { initialUrl: "/account" });
  await fireEvent.press(screen.getByRole("button", { name: "Signed-in devices" }));
  expect(screen).toHavePathname("/devices");
});

it("lists the sessions in the API's order, with no button for this device", async () => {
  serve([PHONE, HERE, LAPTOP]);
  await open();
  await screen.findByText("Work laptop");
  const labels = screen.getAllByText(/^(QRZA app on .*|Work laptop)$/);
  expect(labels.map((node) => node.props.children)).toEqual([
    "QRZA app on iPhone or iPad",
    "QRZA app on Android",
    "Work laptop",
  ]);
  expect(screen.getByText("This device")).toBeTruthy();
  expect(screen.getAllByText(/^Signed in /)).toHaveLength(3);
  expect(screen.getAllByText(/^Last used /)).toHaveLength(3);
  expect(screen.getAllByRole("button", { name: /^Sign out / })).toHaveLength(2);
  expect(screen.queryByRole("button", { name: "Sign out QRZA app on Android" })).toBeNull();
  expect(screen.queryByText("No other signed-in devices.")).toBeNull();
});

it("says when this is the only device", async () => {
  serve([HERE]);
  await open();
  expect(await screen.findByText("No other signed-in devices.")).toBeTruthy();
});

it("signs a device out after asking, then reloads", async () => {
  serve([HERE, PHONE]);
  await open();
  const buttons = await ask(PHONE_BUTTON);
  expect(calls("DELETE")).toHaveLength(0);
  serve([HERE]);
  await confirm(buttons);
  expect(calls("DELETE").map(([path]) => path)).toEqual([`${LIST}/s2`]);
  expect(await screen.findByText("No other signed-in devices.")).toBeTruthy();
  expect(calls("GET")).toHaveLength(2);
});

it("sends nothing when cancelled", async () => {
  serve([HERE, PHONE]);
  await open();
  const buttons = await ask(PHONE_BUTTON);
  expect(buttons[0]).toMatchObject({ style: "cancel" });
  await act(async () => {
    buttons[0].onPress?.();
  });
  expect(calls("DELETE")).toHaveLength(0);
});

it("sends one request while a sign-out runs", async () => {
  serve([HERE, PHONE, LAPTOP], () => new Promise(() => {}));
  await open();
  const buttons = await ask(PHONE_BUTTON);
  await confirm(buttons, 2);
  expect(calls("DELETE")).toHaveLength(1);
  expect(screen.getByRole("button", { name: PHONE_BUTTON })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Sign out Work laptop" })).toBeDisabled();
});

it("reloads without an error when the device is already signed out", async () => {
  serve([HERE, PHONE], () => {
    serve([HERE]);
    throw new ApiError(404, "session_not_found", null);
  });
  await open();
  await confirm(await ask(PHONE_BUTTON));
  expect(await screen.findByText("No other signed-in devices.")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("says so and keeps the list after another failure", async () => {
  serve([HERE, PHONE], () => {
    throw new NetworkError();
  });
  await open();
  await confirm(await ask(PHONE_BUTTON));
  expect(await screen.findByText(/Can't reach QRZA/)).toBeTruthy();
  expect(screen.getByRole("button", { name: PHONE_BUTTON })).toBeEnabled();
  await waitFor(() => expect(calls("GET")).toHaveLength(1));
});

it("retries a failed load", async () => {
  mockApi.handler = () => {
    throw new NetworkError();
  };
  await open();
  const retry = await screen.findByRole("button", { name: "Try again" });
  serve([HERE]);
  await fireEvent.press(retry);
  expect(await screen.findByText("This device")).toBeTruthy();
});

it("shows the place each device was last used in, and credits DB-IP", async () => {
  const openURL = jest.spyOn(Linking, "openURL").mockResolvedValue();
  serve([
    { ...HERE, city: "Lahore", country: "Pakistan" },
    { ...PHONE, city: "Singapore" },
    { ...LAPTOP, country: "Pakistan" },
  ]);
  await open();
  expect(await screen.findByText("Near Lahore, Pakistan")).toBeTruthy();
  expect(screen.getByText("Near Singapore")).toBeTruthy();
  expect(screen.getByText("In Pakistan")).toBeTruthy();
  expect(screen.getByText(/Places are estimated/)).toBeTruthy();
  await fireEvent.press(screen.getByRole("link", { name: "IP Geolocation by DB-IP" }));
  expect(openURL).toHaveBeenCalledWith("https://db-ip.com");
});

it("says nothing about places when none is known", async () => {
  serve([HERE, PHONE]);
  await open();
  expect(await screen.findByText("This device")).toBeTruthy();
  expect(screen.queryByText(/Near|estimated/)).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
});
