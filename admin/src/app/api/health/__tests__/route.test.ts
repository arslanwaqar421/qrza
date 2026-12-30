import { describe, expect, it, vi } from "vitest";

import { GET } from "../route";

// connection() needs a request scope, which only the Next.js server provides.
vi.mock("next/server", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/server")>()),
  connection: () => Promise.resolve(),
}));

describe("GET /api/health", () => {
  it("answers ok, uncached, without calling upstream", async () => {
    const upstream = vi.fn();
    vi.stubGlobal("fetch", upstream);

    const response = await GET();

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ status: "ok" });
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(upstream).not.toHaveBeenCalled();
  });
});
