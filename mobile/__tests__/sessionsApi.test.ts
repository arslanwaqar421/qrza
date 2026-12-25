import { deviceLabel, listSessions, signOutSession } from "../src/api/sessions";

const mockAuthorized = jest.fn(async (_path: string, _options?: unknown): Promise<unknown> => undefined);
jest.mock("../src/auth/session", () => ({
  session: { authorized: (path: string, options?: unknown) => mockAuthorized(path, options) },
}));

it("lists the sessions", async () => {
  mockAuthorized.mockResolvedValueOnce({ items: [{ id: "s1" }] });
  await expect(listSessions()).resolves.toEqual([{ id: "s1" }]);
  expect(mockAuthorized).toHaveBeenCalledWith("/auth/sessions", { signal: undefined });
});

it("signs one out, keeping the id inside its path segment", async () => {
  await signOutSession("a/b?c");
  expect(mockAuthorized).toHaveBeenCalledWith("/auth/sessions/a%2Fb%3Fc", { method: "DELETE" });
  await expect(signOutSession("..")).rejects.toThrow("invalid path segment");
  expect(mockAuthorized).toHaveBeenCalledTimes(1);
});

const WEBKIT = "AppleWebKit/537.36 (KHTML, like Gecko)";

it.each([
  [`Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) ${WEBKIT} Chrome/130.0 Safari/537.36`, "Chrome on macOS"],
  [`Mozilla/5.0 (Windows NT 10.0; Win64; x64) ${WEBKIT} Chrome/130.0 Safari/537.36 Edg/130.0`, "Edge on Windows"],
  [`Mozilla/5.0 (Windows NT 10.0; Win64; x64) ${WEBKIT} Chrome/130.0 Safari/537.36 OPR/115.0`, "Opera on Windows"],
  [`Mozilla/5.0 (Linux; Android 14; K) ${WEBKIT} Chrome/130.0 Mobile Safari/537.36`, "Chrome on Android"],
  [`Mozilla/5.0 (Linux; Android 14; K) ${WEBKIT} SamsungBrowser/26.0 Chrome/122.0 Safari/537.36`, "Samsung Internet on Android"],
  ["Mozilla/5.0 (X11; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0", "Firefox on Linux"],
  [`Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) ${WEBKIT} Chrome/130.0 Safari/537.36`, "Chrome on ChromeOS"],
  [`Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) ${WEBKIT} Version/18.0 Mobile/15E148 Safari/604.1`, "Safari on iPhone"],
  [`Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) ${WEBKIT} CriOS/130.0 Mobile/15E148 Safari/604.1`, "Chrome on iPad"],
  ["QRZA/1 CFNetwork/1568.100.1 Darwin/24.0.0", "QRZA app on iPhone or iPad"],
  ["okhttp/4.12.0", "QRZA app on Android"],
  ["curl/8.6.0", "Unknown device"],
  ["Mozilla/5.0 (compatible)", "Unknown device"],
  ["", "Unknown device"],
  [null, "Unknown device"],
])("reads %s as %s", (userAgent, label) => {
  expect(deviceLabel({ device_name: null, user_agent: userAgent })).toBe(label);
});

it("prefers the device name, unless it is blank", () => {
  expect(deviceLabel({ device_name: "Ayesha's phone", user_agent: "okhttp/4.12.0" })).toBe(
    "Ayesha's phone",
  );
  expect(deviceLabel({ device_name: " ", user_agent: "okhttp/4.12.0" })).toBe("QRZA app on Android");
});
