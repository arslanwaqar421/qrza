import type { NextRequest } from "next/server";

import packageJson from "../../../package.json";
import { apiBaseUrl, forwardClientIp } from "./config";

/**
 * Which app this is, for the API (API spec 1.4): `admin-web/<version>`, from
 * the admin's package.json. The API logs it and can tell an outdated client
 * to update.
 */
export const X_CLIENT = `admin-web/${packageJson.version}`;

/** How long the admin server waits for the API before giving up. */
export const TIMEOUT_MS = 15_000;

export interface BackendCall {
  method: string;
  /** Path under /api/v1, starting with a slash, e.g. "/auth/login". */
  path: string;
  search?: string;
  accessToken?: string;
  body?: string;
  contentType?: string;
  /** An expense ETag the change was based on, e.g. '"3"'. */
  ifMatch?: string;
  /** Makes a retried payment record replay instead of recording twice. */
  idempotencyKey?: string;
  /** The browser's request, for headers the API should see (client IP, user agent). */
  from?: NextRequest;
  /** Binds a Google sign-in's callback to the browser that started it (X-OAuth-Binding). */
  oauthBinding?: string;
}

/** One call to the QRZA API. Never logs, and never follows redirects. */
export async function callBackend(call: BackendCall): Promise<Response> {
  const headers = new Headers({ Accept: "application/json", "X-Client": X_CLIENT });
  if (call.accessToken) headers.set("Authorization", `Bearer ${call.accessToken}`);
  if (call.body !== undefined) headers.set("Content-Type", call.contentType ?? "application/json");
  if (call.ifMatch) headers.set("If-Match", call.ifMatch);
  if (call.idempotencyKey) headers.set("Idempotency-Key", call.idempotencyKey);
  if (call.oauthBinding) headers.set("X-OAuth-Binding", call.oauthBinding);
  const userAgent = call.from?.headers.get("user-agent");
  if (userAgent) headers.set("User-Agent", userAgent.slice(0, 512));
  const requestId = call.from?.headers.get("x-request-id");
  if (requestId && /^[A-Za-z0-9-]{1,64}$/.test(requestId)) headers.set("X-Request-ID", requestId);
  if (forwardClientIp()) {
    const forwardedFor = call.from?.headers.get("x-forwarded-for");
    if (forwardedFor) headers.set("X-Forwarded-For", forwardedFor);
  }
  return fetch(`${apiBaseUrl()}/api/v1${call.path}${call.search ?? ""}`, {
    method: call.method,
    headers,
    body: call.body,
    redirect: "manual",
    cache: "no-store",
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
}
