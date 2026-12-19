import { REMOVE_DEVICE_TIMEOUT_MS, removePushDevice } from "../src/api/notifications";

const mockRequest = jest.fn();
jest.mock("../src/api/http", () => ({
  ...jest.requireActual("../src/api/http"),
  request: (...args: unknown[]) => mockRequest(...args),
}));
jest.mock("../src/auth/session", () => ({ session: { authorized: jest.fn() } }));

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
