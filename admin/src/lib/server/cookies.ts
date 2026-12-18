import type { NextRequest, NextResponse } from "next/server";

import { isProduction } from "./config";

/** Tokens as the API returns them from sign-in and refresh. */
export interface TokenPair {
  access_token: string;
  expires_in: number;
  refresh_token: string;
  refresh_expires_at: string;
}

/** Seconds before the access token's real expiry that its cookie is dropped. */
const ACCESS_EARLY_EXPIRY_SECONDS = 30;

function names(): { access: string; refresh: string } {
  // __Host- cookies must be Secure, have Path=/ and no Domain, so no other
  // subdomain can set or read them.
  const prefix = isProduction() ? "__Host-" : "";
  return { access: `${prefix}qrza_at`, refresh: `${prefix}qrza_rt` };
}

function baseOptions() {
  return {
    httpOnly: true,
    secure: isProduction(),
    sameSite: "strict" as const,
    path: "/",
  };
}

export function readTokens(request: NextRequest): { access?: string; refresh?: string } {
  const { access, refresh } = names();
  return {
    access: request.cookies.get(access)?.value || undefined,
    refresh: request.cookies.get(refresh)?.value || undefined,
  };
}

export function setTokens(response: NextResponse, pair: TokenPair, now: Date = new Date()): void {
  const { access, refresh } = names();
  const accessMaxAge = Math.max(0, Math.floor(pair.expires_in) - ACCESS_EARLY_EXPIRY_SECONDS);
  const refreshMaxAge = Math.max(
    0,
    Math.floor((Date.parse(pair.refresh_expires_at) - now.getTime()) / 1000),
  );
  response.cookies.set(access, pair.access_token, { ...baseOptions(), maxAge: accessMaxAge });
  response.cookies.set(refresh, pair.refresh_token, { ...baseOptions(), maxAge: refreshMaxAge });
}

export function clearTokens(response: NextResponse): void {
  const { access, refresh } = names();
  response.cookies.set(access, "", { ...baseOptions(), maxAge: 0 });
  response.cookies.set(refresh, "", { ...baseOptions(), maxAge: 0 });
}
