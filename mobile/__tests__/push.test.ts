import type { SignOutTask } from "../src/auth/session";

const PROJECT = "3f2504e0-4f89-41d3-9a0c-0305e82c3301";
const DEVICE = "6f9619ff-8b86-4d01-b42d-00cf4fc964ff";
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
  mockApi.registerPushDevice.mockResolvedValue({
    id: DEVICE,
    platform: "ios",
    app_version: "1.0.0",
    created_at: "2026-12-18T00:00:00Z",
  });
  stop = push.startPush();
});

afterEach(() => stop());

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
    mockNotifications.getExpoPushTokenAsync.mockResolvedValueOnce({ type: "expo", data: "nope" });
    expect(await enablePush({ ask: false })).toBe("failed");
    mockApi.registerPushDevice.mockRejectedValueOnce(new Error("500"));
    expect(await enablePush({ ask: false })).toBe("failed");
  });

  it("removes the device and clears the screen on sign-out", async () => {
    await enablePush({ ask: false });
    await Promise.all(mockSession.tasks.map((task) => task("access-1")));
    expect(mockApi.removePushDevice).toHaveBeenCalledWith(DEVICE, "access-1");
    expect(mockNotifications.dismissAllNotificationsAsync).toHaveBeenCalled();
    expect(mockStore.size).toBe(0);
    // Registered again at the next sign-in.
    await enablePush({ ask: false });
    expect(mockApi.registerPushDevice).toHaveBeenCalledTimes(2);
  });

  it("finds the device saved by an earlier app run when signing out", async () => {
    mockStore.set("qrza.push_device_id", DEVICE);
    await Promise.all(mockSession.tasks.map((task) => task("access-1")));
    expect(mockApi.removePushDevice).toHaveBeenCalledWith(DEVICE, "access-1");
  });

  it("only forgets the device when signing out without a token", async () => {
    await enablePush({ ask: false });
    await Promise.all(mockSession.tasks.map((task) => task(null)));
    expect(mockApi.removePushDevice).not.toHaveBeenCalled();
    expect(mockStore.size).toBe(0);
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
