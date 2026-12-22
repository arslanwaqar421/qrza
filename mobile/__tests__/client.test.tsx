import { render, screen } from "@testing-library/react-native";
import { act } from "react";

import {
  clientHeader,
  isUpdateRecommended,
  noteClientUpdate,
  X_CLIENT,
} from "../src/api/client";
import { request } from "../src/api/http";
import { UpdateBanner } from "../src/ui/UpdateBanner";

jest.mock("expo-constants", () => ({
  __esModule: true,
  default: { expoConfig: { version: "1.4.0" } },
}));

const fetchMock = jest.fn();

beforeEach(() => {
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  fetchMock.mockReset();
});

describe("X-Client", () => {
  it.each([
    ["ios", "1.4.0", "ios/1.4.0"],
    ["android", "10.0.12", "android/10.0.12"],
    ["web", "1.4.0", null],
    ["ios", "1.4", null],
    ["ios", "1.4.0-beta", null],
    ["android", undefined, null],
  ])("%s %s is %s", (os, version, header) => {
    expect(clientHeader(os, version)).toBe(header);
  });

  it("is sent on every request, from the build's version", async () => {
    expect(X_CLIENT).toBe("ios/1.4.0");
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await request("/me");
    expect(fetchMock.mock.calls[0][1].headers["X-Client"]).toBe(X_CLIENT);
  });
});

describe("update notice", () => {
  it("shows the banner once the API recommends an update, and keeps it", async () => {
    await render(<UpdateBanner />);
    expect(screen.queryByText("Update QRZA")).toBeNull();
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await request("/me");
    noteClientUpdate("something-else");
    expect(isUpdateRecommended()).toBe(false);
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ code: "not_found" }), {
        status: 404,
        headers: { "X-Client-Update": "recommended" },
      }),
    );
    await act(async () => {
      await request("/me").catch(() => undefined);
    });
    expect(isUpdateRecommended()).toBe(true);
    expect(screen.getByText("Update QRZA")).toBeTruthy();
    expect(screen.getByText(/Update it from the App Store/)).toBeTruthy();
    noteClientUpdate(null);
    expect(isUpdateRecommended()).toBe(true);
  });
});
