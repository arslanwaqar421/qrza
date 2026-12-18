import { describe, expect, it } from "vitest";

import { isSameOriginWrite } from "../csrf";
import { ORIGIN, request } from "./helpers";

describe("isSameOriginWrite", () => {
  it("lets reads through", () => {
    expect(isSameOriginWrite(request("/api/bff/me"))).toBe(true);
  });

  it("accepts a same-origin write with the header", () => {
    const req = request("/api/bff/x", {
      method: "POST",
      headers: { origin: ORIGIN, "x-qrza-csrf": "1" },
    });
    expect(isSameOriginWrite(req)).toBe(true);
  });

  it("accepts Sec-Fetch-Site same-origin when Origin is missing", () => {
    const req = request("/api/bff/x", {
      method: "DELETE",
      headers: { "sec-fetch-site": "same-origin", "x-qrza-csrf": "1" },
    });
    expect(isSameOriginWrite(req)).toBe(true);
  });

  it.each([
    [{ origin: ORIGIN }],
    [{ origin: "https://evil.test", "x-qrza-csrf": "1" }],
    [{ origin: "null", "x-qrza-csrf": "1" }],
    [{ "x-qrza-csrf": "1" }],
    [{ "sec-fetch-site": "cross-site", "x-qrza-csrf": "1" }],
  ])("refuses a write with %j", (headers) => {
    expect(isSameOriginWrite(request("/api/bff/x", { method: "PATCH", headers }))).toBe(false);
  });
});
