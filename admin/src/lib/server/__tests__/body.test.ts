import { describe, expect, it } from "vitest";

import { readBodyText } from "../body";
import { request } from "./helpers";

describe("readBodyText", () => {
  it("reads a body within the limit", async () => {
    const req = request("/x", { method: "POST", body: '{"name":"Flat 4"}' });
    expect(await readBodyText(req, 1024)).toBe('{"name":"Flat 4"}');
  });

  it("counts bytes, not characters", async () => {
    const req = request("/x", { method: "POST", body: "é".repeat(3) });
    expect(await readBodyText(req, 5)).toBeNull();
  });

  it("stops reading past the limit", async () => {
    const req = request("/x", { method: "POST", body: "a".repeat(5000) });
    expect(await readBodyText(req, 4096)).toBeNull();
  });

  it("refuses a declared length over the limit without reading", async () => {
    const fake = { headers: new Headers({ "content-length": "5000" }), body: null };
    expect(await readBodyText(fake, 4096)).toBeNull();
  });

  it("reads no body as empty", async () => {
    expect(await readBodyText(request("/x", { method: "POST" }), 10)).toBe("");
  });
});
