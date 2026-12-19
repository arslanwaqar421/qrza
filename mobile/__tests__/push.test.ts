import { Platform } from "react-native";

import type { SignOutFinish, SignOutTask } from "../src/auth/session";

const PROJECT = "3f2504e0-4f89-41d3-9a0c-0305e82c3301";
const DEVICE = "6f9619ff-8b86-4d01-b42d-00cf4fc964ff";
const DEVICE_B = "7a1b2c3d-8b86-4d01-b42d-00cf4fc964ff";
const TOKEN = "ExponentPushToken[abc_DEF-123]";

const mockConstants = {
  expoConfig: { version: "1.0.0", extra: { eas: { projectId: PROJECT } } } as Record<
    string,
    unknown
  >,
  easConfig: null as null | { projectId?: string },
};
jest.mock("expo-constants", () => ({
  __esModule: true,
  get default() {
    return mockConstants;
  },
}));

const mockNotifications = {
  AndroidImportance: { HIGH: 4 },
  getPermissionsAsync: jest.fn(),
  requestPermissionsAsync: jest.fn(),
  getExpoPushTokenAsync: jest.fn(),
  setNotificationChannelAsync: jest.fn(async () => null),
  setNotificationHandler: jest.fn(),
  dismissAllNotificationsAsync: jest.fn(async () => {}),
  setBadgeCountAsync: jest.fn(async () => true),
  unregisterForNotificationsAsync: jest.fn(async () => {}),
  getLastNotificationResponse: jest.fn((): unknown => null),
  clearLastNotificationResponse: jest.fn(),
  responseListener: null as ((response: unknown) => void) | null,
  addNotificationResponseReceivedListener: jest.fn((listener: (response: unknown) => void) => {
    mockNotifications.responseListener = listener;
    return { remove: () => (mockNotifications.responseListener = null) };
  }),
};
jest.mock("expo-notifications", () => mockNotifications);

const mockStore = new Map<string, string>();
jest.mock("expo-secure-store", () => ({
  WHEN_UNLOCKED_THIS_DEVICE_ONLY: 1,
  getItemAsync: jest.fn(async (key: string) => mockStore.get(key) ?? null),
  setItemAsync: jest.fn(async (key: string, value: string) => {
    mockStore.set(key, value);
  }),
  deleteItemAsync: jest.fn(async (key: string) => {
    mockStore.delete(key);
  }),
}));

const mockApi = {
  registerPushDevice: jest.fn(),
  removePushDevice: jest.fn(async () => {}),
};
jest.mock("../src/api/notifications", () => mockApi);

const mockSession = {
  state: { status: "signedIn", user: { id: "u1" } } as { status: string; user?: { id: string } },
  tasks: [] as SignOutTask[],
  listeners: [] as (() => void)[],
  getState() {
    return this.state;
  },
  onSignOut(task: SignOutTask) {
    this.tasks.push(task);
    return () => {
      this.tasks = this.tasks.filter((item) => item !== task);
    };
  },
  subscribe(listener: () => void) {
    this.listeners.push(listener);
    return () => {
      this.listeners = this.listeners.filter((item) => item !== listener);
    };
  },
};
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

type Push = typeof import("../src/notifications/push");
// Required only once this file's mocks exist (imports would run before them).
let push: Push;
beforeAll(() => {
  push = jest.requireActual<Push>("../src/notifications/push");
});
const enablePush: Push["enablePush"] = (options) => push.enablePush(options);
const pushStatus: Push["pushStatus"] = () => push.pushStatus();

type Handler = { handleNotification: () => Promise<Record<string, boolean>> };

function signIn(id: string) {
  mockSession.state = { status: "signedIn", user: { id } };
  mockSession.listeners.forEach((listener) => listener());
}

/**
 * Sign out the way Session does: start the tasks while still signed in, end
 * the session (listeners fire), and return what finishes them later.
 */
function startSignOut() {
  const finishes = mockSession.tasks
    .map((task) => task())
    .filter((finish): finish is SignOutFinish => typeof finish === "function");
  mockSession.state = { status: "signedOut" };
  mockSession.listeners.forEach((listener) => listener());
  return (token: string | null, superseded = false) =>
    Promise.all(finishes.map((finish) => finish(token, { superseded: () => superseded })));
}

function tap(identifier: string) {
  return {
    actionIdentifier: "expo.modules.notifications.actions.DEFAULT",
    notification: { date: 0, request: { identifier, content: { data: {} } } },
  };
}

const granted = { granted: true, canAskAgain: true, status: "granted" };
const undetermined = { granted: false, canAskAgain: true, status: "undetermined" };
const denied = { granted: false, canAskAgain: false, status: "denied" };

let stop: () => void = () => {};

beforeEach(() => {
  jest.clearAllMocks();
  push.resetPushForTests();
  mockStore.clear();
  mockSession.state = { status: "signedIn", user: { id: "u1" } };
  mockConstants.expoConfig = { version: "1.0.0", extra: { eas: { projectId: PROJECT } } };
  mockConstants.easConfig = null;
  mockNotifications.getPermissionsAsync.mockResolvedValue(granted);
  mockNotifications.requestPermissionsAsync.mockResolvedValue(granted);
  mockNotifications.getExpoPushTokenAsync.mockResolvedValue({ type: "expo", data: TOKEN });
  mockNotifications.getLastNotificationResponse.mockReturnValue(null);
  mockApi.registerPushDevice.mockResolvedValue({
    id: DEVICE,
    platform: "ios",
    app_version: "1.0.0",
    created_at: "2026-12-18T00:00:00Z",
  });
  stop = push.startPush();
});

afterEach(() => {
  stop();
  jest.restoreAllMocks();
});

describe("push", () => {
  it("is unavailable without an EAS project id, and touches nothing", async () => {
    mockConstants.expoConfig = { version: "1.0.0" };
    expect(await pushStatus()).toBe("unavailable");
    expect(await enablePush({ ask: true })).toBe("unavailable");
    expect(mockNotifications.getPermissionsAsync).not.toHaveBeenCalled();
    expect(mockNotifications.requestPermissionsAsync).not.toHaveBeenCalled();
    expect(mockApi.registerPushDevice).not.toHaveBeenCalled();
  });

  it("refuses a project id that isn't a UUID", async () => {
    mockConstants.expoConfig = { extra: { eas: { projectId: "made-up" } } };
    expect(await pushStatus()).toBe("unavailable");
  });

  it("never asks for permission unless told to", async () => {
    mockNotifications.getPermissionsAsync.mockResolvedValue(undetermined);
    expect(await enablePush({ ask: false })).toBe("ask");
    expect(mockNotifications.requestPermissionsAsync).not.toHaveBeenCalled();
    expect(mockApi.registerPushDevice).not.toHaveBeenCalled();
  });

  it("asks when told to, then registers the token with the project id", async () => {
    mockNotifications.getPermissionsAsync.mockResolvedValueOnce(undetermined);
    expect(await enablePush({ ask: true })).toBe("on");
    expect(mockNotifications.requestPermissionsAsync).toHaveBeenCalledTimes(1);
    expect(mockNotifications.getExpoPushTokenAsync).toHaveBeenCalledWith({ projectId: PROJECT });
    expect(mockApi.registerPushDevice).toHaveBeenCalledWith({
      expo_push_token: TOKEN,
      platform: "ios",
      app_version: "1.0.0",
    });
    expect(await pushStatus()).toBe("on");
  });

  it("registers once per sign-in and app run", async () => {
    await enablePush({ ask: false });
    await enablePush({ ask: false });
    expect(mockApi.registerPushDevice).toHaveBeenCalledTimes(1);
  });

  it("says blocked when the system won't ask again", async () => {
    mockNotifications.getPermissionsAsync.mockResolvedValue(denied);
    expect(await enablePush({ ask: true })).toBe("blocked");
    expect(mockNotifications.requestPermissionsAsync).not.toHaveBeenCalled();
  });

  it("fails quietly when the token or registration fails, or the token looks wrong", async () => {
    mockNotifications.getExpoPushTokenAsync.mockRejectedValueOnce(new Error("offline"));
    expect(await enablePush({ ask: false })).toBe("failed");
    // Retries the person asks for (quiet ones wait after a failure).
    mockNotifications.getExpoPushTokenAsync.mockResolvedValueOnce({ type: "expo", data: "nope" });
    expect(await enablePush({ ask: true })).toBe("failed");
    mockApi.registerPushDevice.mockRejectedValueOnce(new Error("500"));
    expect(await enablePush({ ask: true })).toBe("failed");
    expect(mockApi.registerPushDevice).toHaveBeenCalledTimes(1);
  });

  it("removes the device and clears the screen on sign-out", async () => {
    await enablePush({ ask: false });
    await startSignOut()("access-1");
    expect(mockApi.removePushDevice).toHaveBeenCalledWith(DEVICE, "access-1");
    expect(mockNotifications.unregisterForNotificationsAsync).not.toHaveBeenCalled();
    expect(mockNotifications.dismissAllNotificationsAsync).toHaveBeenCalled();
    expect(mockStore.size).toBe(0);
    // Registered again at the next sign-in.
    signIn("u1");
    await enablePush({ ask: false });
    expect(mockApi.registerPushDevice).toHaveBeenCalledTimes(2);
  });

  it("finds the device saved by an earlier app run when signing out", async () => {
    mockStore.set("qrza.push_device_id", DEVICE);
    await startSignOut()("access-1");
    expect(mockApi.removePushDevice).toHaveBeenCalledWith(DEVICE, "access-1");
    expect(mockStore.size).toBe(0);
  });

  it("unregisters the phone from push when signing out without a token", async () => {
    await enablePush({ ask: false });
    await startSignOut()(null);
    expect(mockApi.removePushDevice).not.toHaveBeenCalled();
    expect(mockNotifications.unregisterForNotificationsAsync).toHaveBeenCalledTimes(1);
    expect(mockStore.size).toBe(0);
    // The next sign-in gets a token again, only once unregistering finished.
    let unregistered = false;
    mockNotifications.unregisterForNotificationsAsync.mockImplementationOnce(async () => {
      await Promise.resolve();
      unregistered = true;
    });
    signIn("u1");
    await enablePush({ ask: false });
    await startSignOut()(null);
    signIn("u2");
    mockNotifications.getExpoPushTokenAsync.mockImplementationOnce(async () => {
      expect(unregistered).toBe(true);
      return { type: "expo", data: TOKEN };
    });
    expect(await enablePush({ ask: false })).toBe("on");
    expect(mockApi.registerPushDevice).toHaveBeenCalledTimes(3);
  });

  it("unregisters the phone when removing the device fails or times out", async () => {
    await enablePush({ ask: false });
    mockApi.removePushDevice.mockRejectedValueOnce(new Error("timeout"));
    await startSignOut()("access-1");
    expect(mockNotifications.unregisterForNotificationsAsync).toHaveBeenCalledTimes(1);
  });

  it("leaves a newer sign-in's registration alone when a sign-out finishes late", async () => {
    await enablePush({ ask: false });
    const finish = startSignOut();
    // The person signs in again while the sign-out still waits on a refresh.
    signIn("u2");
    mockApi.registerPushDevice.mockResolvedValueOnce({
      id: DEVICE_B,
      platform: "ios",
      app_version: "1.0.0",
      created_at: "",
    });
    expect(await enablePush({ ask: false })).toBe("on");
    expect(mockStore.get("qrza.push_device_id")).toBe(DEVICE_B);
    const dismissed = mockNotifications.dismissAllNotificationsAsync.mock.calls.length;

    await finish("access-old", true);
    // Only the ended sign-in's device goes; the new one stays registered here.
    expect(mockApi.removePushDevice).toHaveBeenCalledTimes(1);
    expect(mockApi.removePushDevice).toHaveBeenCalledWith(DEVICE, "access-old");
    expect(mockNotifications.unregisterForNotificationsAsync).not.toHaveBeenCalled();
    expect(mockNotifications.dismissAllNotificationsAsync).toHaveBeenCalledTimes(dismissed);
    expect(mockStore.get("qrza.push_device_id")).toBe(DEVICE_B);
    expect(await pushStatus()).toBe("on");
  });

  it("never unregisters or forgets a newer sign-in when a late sign-out has no token", async () => {
    mockStore.set("qrza.push_device_id", DEVICE);
    const finish = startSignOut();
    signIn("u2");
    mockApi.registerPushDevice.mockResolvedValueOnce({
      id: DEVICE_B,
      platform: "ios",
      app_version: "1.0.0",
      created_at: "",
    });
    expect(await enablePush({ ask: false })).toBe("on");
    await finish(null, true);
    expect(mockApi.removePushDevice).not.toHaveBeenCalled();
    expect(mockNotifications.unregisterForNotificationsAsync).not.toHaveBeenCalled();
    expect(mockStore.get("qrza.push_device_id")).toBe(DEVICE_B);
    expect(await pushStatus()).toBe("on");
  });

  it("shows a push on screen only while someone is signed in", async () => {
    const handler = mockNotifications.setNotificationHandler.mock.calls[0][0] as Handler;
    expect((await handler.handleNotification()).shouldShowBanner).toBe(true);
    mockSession.state = { status: "signedOut" };
    const hidden = await handler.handleNotification();
    expect(hidden.shouldShowBanner).toBe(false);
    expect(hidden.shouldShowList).toBe(false);
  });

  it("is unavailable on Android without FCM in the build", async () => {
    jest.replaceProperty(Platform, "OS", "android");
    expect(push.pushConfigured()).toBe(false);
    expect(await enablePush({ ask: true })).toBe("unavailable");
    expect(mockNotifications.getExpoPushTokenAsync).not.toHaveBeenCalled();
    mockConstants.expoConfig = {
      version: "1.0.0",
      extra: { eas: { projectId: PROJECT }, androidPush: true },
    };
    expect(push.pushConfigured()).toBe(true);
    expect(await enablePush({ ask: false })).toBe("on");
    expect(mockApi.registerPushDevice).toHaveBeenCalledWith(
      expect.objectContaining({ platform: "android" }),
    );
  });

  it("doesn't retry quietly soon after a failure, only when asked", async () => {
    const now = jest.spyOn(Date, "now").mockReturnValue(1_000_000);
    mockNotifications.getExpoPushTokenAsync.mockRejectedValueOnce(new Error("service"));
    expect(await enablePush({ ask: false })).toBe("failed");
    expect(await enablePush({ ask: false })).toBe("failed");
    expect(mockNotifications.getExpoPushTokenAsync).toHaveBeenCalledTimes(1);
    // The person's own retry goes through.
    expect(await enablePush({ ask: true })).toBe("on");
    expect(mockNotifications.getExpoPushTokenAsync).toHaveBeenCalledTimes(2);
    // And after a while, quiet retries come back.
    resetAndFail();
    expect(await enablePush({ ask: false })).toBe("failed");
    now.mockReturnValue(1_000_000 + push.QUIET_RETRY_MS + 1);
    expect(await enablePush({ ask: false })).toBe("on");
    now.mockRestore();

    function resetAndFail() {
      push.resetPushForTests();
      mockNotifications.getExpoPushTokenAsync.mockRejectedValueOnce(new Error("service"));
    }
  });

  it("opens a recent launch tap for the person signed in, and drops an old one", async () => {
    const now = jest.spyOn(Date, "now").mockReturnValue(5_000_000);
    stop();
    mockNotifications.getLastNotificationResponse.mockReturnValue(tap("push-1"));
    stop = push.startPush();
    now.mockReturnValue(5_000_000 + 60_000);
    expect(push.takeLaunchResponse()).toEqual(tap("push-1"));
    now.mockReturnValue(5_000_000 + push.LAUNCH_RESPONSE_MAX_AGE_MS + 1);
    expect(push.takeLaunchResponse()).toBeNull();
    expect(mockNotifications.clearLastNotificationResponse).toHaveBeenCalled();
    now.mockRestore();
  });

  it("drops a tap from before a sign-out, or made while nobody is signed in", async () => {
    stop();
    mockSession.state = { status: "loading" };
    mockNotifications.getLastNotificationResponse.mockReturnValue(tap("push-1"));
    stop = push.startPush();
    // No saved sign-in: whoever signs in next must not get it.
    mockSession.state = { status: "signedOut" };
    mockSession.listeners.forEach((listener) => listener());
    expect(mockNotifications.clearLastNotificationResponse).toHaveBeenCalledTimes(1);
    // A tap while signed out is dropped as it comes.
    mockNotifications.responseListener?.(tap("push-2"));
    expect(mockNotifications.clearLastNotificationResponse).toHaveBeenCalledTimes(2);
    mockNotifications.getLastNotificationResponse.mockReturnValue(null);
    signIn("u2");
    expect(push.takeLaunchResponse()).toBeNull();
  });

  it("clears shown pushes when a sign-in ends without a sign-out", async () => {
    await enablePush({ ask: false });
    mockSession.state = { status: "signedOut" };
    mockSession.listeners.forEach((listener) => listener());
    await Promise.resolve();
    expect(mockNotifications.dismissAllNotificationsAsync).toHaveBeenCalledTimes(1);
    expect(await pushStatus()).toBe("failed");
    // Further changes while signed out clear nothing more.
    mockSession.listeners.forEach((listener) => listener());
    await Promise.resolve();
    expect(mockNotifications.dismissAllNotificationsAsync).toHaveBeenCalledTimes(1);
  });

  it("keeps nothing when the person signed out while registering", async () => {
    mockApi.registerPushDevice.mockImplementationOnce(async () => {
      mockSession.state = { status: "signedOut" };
      return { id: DEVICE, platform: "ios", app_version: "1.0.0", created_at: "" };
    });
    expect(await enablePush({ ask: false })).toBe("failed");
    expect(mockStore.size).toBe(0);
  });
});
