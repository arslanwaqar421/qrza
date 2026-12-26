import type { NextRequest, NextResponse } from "next/server";

import type { Restorable } from "@/lib/client/api";

import { isProduction } from "./config";

/**
 * The ticket that brings back a deactivated account, or one whose deletion was
 * requested (docs/decisions.md, 2026-12-23 and 2026-12-25). After a password
 * sign-in the page holds it in memory. After Google's return there is no page
 * yet, so it waits in this short-lived httpOnly cookie, never in a URL. Strict:
 * only the sign-in page's own calls to /api/session/restore bring it back.
 */
export interface Restore {
  kind: Restorable;
  ticket: string;
  /** When a requested deletion takes effect; null for a deactivated account. */
  deletionAt: string | null;
}

/** The API's refusal code and the field its ticket comes in, for each kind. */
const REFUSALS: Record<string, { kind: Restorable; ticket: string; expires: string }> = {
  account_deactivated: {
    kind: "deactivated",
    ticket: "reactivation_ticket",
    expires: "reactivation_expires_at",
  },
  account_deletion_requested: {
    kind: "deletion_requested",
    ticket: "cancellation_ticket",
    expires: "cancellation_expires_at",
  },
};

/** The API call that spends each kind of ticket. */
export const RESTORE_PATH: Record<Restorable, string> = {
  deactivated: "/auth/reactivate",
  deletion_requested: "/auth/cancel-deletion",
};

/** No ticket lives longer than this at the API. */
const RESTORE_COOKIE_SECONDS = 600;
const TICKET = /^[A-Za-z0-9_-]{20,256}$/;

export function isTicket(value: unknown): value is string {
  return typeof value === "string" && TICKET.test(value);
}

export function isRestorable(value: unknown): value is Restorable {
  return typeof value === "string" && Object.hasOwn(RESTORE_PATH, value);
}

function name(): string {
  return `${isProduction() ? "__Host-" : ""}qrza_restore`;
}

function options(maxAge: number) {
  return {
    httpOnly: true,
    secure: isProduction(),
    sameSite: "strict" as const,
    path: "/",
    maxAge,
  };
}

/** The ticket in a sign-in refusal from the API, or null for any other answer. */
export function restoreFrom(body: unknown): (Restore & { expiresAt: string }) | null {
  if (typeof body !== "object" || body === null) return null;
  const fields = body as Record<string, unknown>;
  if (typeof fields.code !== "string" || !Object.hasOwn(REFUSALS, fields.code)) return null;
  const refusal = REFUSALS[fields.code];
  const ticket = fields[refusal.ticket];
  const expiresAt = fields[refusal.expires];
  if (!isTicket(ticket) || typeof expiresAt !== "string") return null;
  const deletionAt = typeof fields.deletion_at === "string" ? fields.deletion_at : null;
  return { kind: refusal.kind, ticket, deletionAt, expiresAt };
}

export function setRestore(
  response: NextResponse,
  { expiresAt, ...restore }: Restore & { expiresAt: string },
  now: Date = new Date(),
): void {
  const left = Math.floor((Date.parse(expiresAt) - now.getTime()) / 1000);
  const maxAge = Number.isNaN(left) ? 0 : Math.min(Math.max(left, 0), RESTORE_COOKIE_SECONDS);
  const value = Buffer.from(JSON.stringify(restore)).toString("base64url");
  response.cookies.set(name(), value, options(maxAge));
}

export function readRestore(request: NextRequest): Restore | null {
  const raw = request.cookies.get(name())?.value;
  if (!raw) return null;
  let saved: unknown;
  try {
    saved = JSON.parse(Buffer.from(raw, "base64url").toString("utf8"));
  } catch {
    return null;
  }
  const { kind, ticket, deletionAt } = (saved ?? {}) as Record<string, unknown>;
  if (!isRestorable(kind) || !isTicket(ticket)) return null;
  return { kind, ticket, deletionAt: typeof deletionAt === "string" ? deletionAt : null };
}

export function clearRestore(response: NextResponse): void {
  response.cookies.set(name(), "", options(0));
}
