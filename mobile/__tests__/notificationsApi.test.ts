import {
  getNotificationPreferences,
  REMOVE_DEVICE_TIMEOUT_MS,
  removePushDevice,
  saveNotificationPreferences,
} from "../src/api/notifications";
import { session } from "../src/auth/session";

const mockRequest = jest.fn();
jest.mock("../src/api/http", () => ({
  ...jest.requireActual("../src/api/http"),
  request: (...args: unknown[]) => mockRequest(...args),
}));
jest.mock("../src/auth/session", () => ({ session: { authorized: jest.fn() } }));

describe("notification preferences", () => {
  it("reads the matrix with GET and the caller's signal", async () => {
    const signal = new AbortController().signal;
    jest.mocked(session.authorized).mockResolvedValueOnce({ items: [] });
    await getNotificationPreferences(signal);
    expect(session.authorized).toHaveBeenLastCalledWith("/me/notification-preferences", { signal });
  });

  it("saves with PUT and leaves `mandatory` out of the body", async () => {
    jest.mocked(session.authorized).mockResolvedValueOnce({ items: [] });
    const loaded = [
      { category: "expense_added", mandatory: false, channels: { in_app: false, push: true, email: false } },
      { category: "security", mandatory: true, channels: { in_app: true, push: true, email: true } },
    ];
    await saveNotificationPreferences(loaded);
    expect(session.authorized).toHaveBeenLastCalledWith("/me/notification-preferences", {
      method: "PUT",
      body: {
        items: [
          { category: "expense_added", channels: { in_app: false, push: true, email: false } },
          { category: "security", channels: { in_app: true, push: true, email: true } },
        ],
      },
    });
  });
});

describe("push devices", () => {
  it("removes a device at sign-out with the given token and a short timeout", async () => {
    mockRequest.mockResolvedValue(undefined);
    await removePushDevice("6f9619ff-8b86-4d01-b42d-00cf4fc964ff", "access-1");
    expect(mockRequest).toHaveBeenCalledWith(
      "/me/push-devices/6f9619ff-8b86-4d01-b42d-00cf4fc964ff",
      { method: "DELETE", accessToken: "access-1", timeoutMs: REMOVE_DEVICE_TIMEOUT_MS },
    );
    expect(REMOVE_DEVICE_TIMEOUT_MS).toBeLessThanOrEqual(5_000);
  });
});
