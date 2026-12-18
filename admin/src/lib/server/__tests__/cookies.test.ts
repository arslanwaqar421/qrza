import { NextResponse } from "next/server";
import { describe, expect, it, vi } from "vitest";

import { clearTokens, readTokens, setTokens } from "../cookies";
import { PAIR, request } from "./helpers";

function setCookies(response: NextResponse): string[] {
  return response.headers.getSetCookie();
}

describe("session cookies", () => {
  it("are httpOnly, SameSite=Strict and expire before the token does", () => {
    const now = new Date("2026-12-18T00:00:00Z");
    const response = new NextResponse(null);
    setTokens(response, { ...PAIR, refresh_expires_at: "2026-12-19T00:00:00Z" }, now);
    const [access, refresh] = setCookies(response);
    expect(access).toMatch(/^qrza_at=access-2;/);
    expect(access).toMatch(/HttpOnly/i);
    expect(access).toMatch(/SameSite=strict/i);
    expect(access).toMatch(/Path=\//);
    expect(access).toMatch(/Max-Age=870/);
    expect(refresh).toMatch(/^qrza_rt=refresh-2;/);
    expect(refresh).toMatch(/Max-Age=86400/);
  });

  it("use the __Host- prefix and Secure in production", () => {
    vi.stubEnv("NODE_ENV", "production");
    const response = new NextResponse(null);
    setTokens(response, PAIR);
    for (const cookie of setCookies(response)) {
      expect(cookie).toMatch(/^__Host-qrza_(at|rt)=/);
      expect(cookie).toMatch(/Secure/);
    }
    const req = request("/", { cookies: { "__Host-qrza_at": "a", "__Host-qrza_rt": "r" } });
    expect(readTokens(req)).toEqual({ access: "a", refresh: "r" });
  });

  it("clear both cookies", () => {
    const response = new NextResponse(null);
    clearTokens(response);
    const cookies = setCookies(response);
    expect(cookies).toHaveLength(2);
    for (const cookie of cookies) expect(cookie).toMatch(/Max-Age=0/);
  });

  it("read nothing from an empty jar", () => {
    expect(readTokens(request("/"))).toEqual({ access: undefined, refresh: undefined });
  });
});
