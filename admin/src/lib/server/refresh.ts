import { createHash } from "node:crypto";

import type { TokenPair } from "./cookies";

/** ok: false only when the API refused the refresh token (a definitive sign-out). */
export type RefreshResult = { ok: true; pair: TokenPair } | { ok: false };

/**
 * The refresh could not be done now (API unreachable, timed out, rate limited,
 * 5xx or an unreadable answer). The session may still be good, so its cookies
 * stay; the route answers 503.
 */
export class RefreshUnavailableError extends Error {
  constructor(readonly retryAfter: string | null = null) {
    super("session refresh unavailable");
  }
}

/**
 * The API keeps no grace window for refresh tokens: a second use of one revokes
 * the whole session. Two tabs (or two parallel requests) refreshing at the same
 * moment would sign the user out. So refreshes are single-flight per token, and
 * a successful result is remembered briefly, keyed by a hash of the old token,
 * for callers that arrive just after it was used.
 *
 * This state lives in one admin server process. Running several admin processes
 * behind a load balancer would need sticky sessions (or a shared store) for the
 * same guarantee.
 *
 * Kept longer than the API call timeout (backend.ts TIMEOUT_MS), so a request
 * whose refresh succeeded but whose API call then hung still finds the new
 * pair here if the browser retries with the old token.
 */
export const REMEMBER_MS = 30_000;

const inFlight = new Map<string, Promise<RefreshResult>>();
const recent = new Map<string, { pair: TokenPair; until: number }>();

function key(refreshToken: string): string {
  return createHash("sha256").update(refreshToken).digest("hex");
}

function forget(now: number): void {
  for (const [k, entry] of recent) if (entry.until <= now) recent.delete(k);
}

/** Every caller waiting on one exchange gets its result, or its error. */
export async function refreshOnce(
  refreshToken: string,
  exchange: (token: string) => Promise<RefreshResult>,
  now: () => number = Date.now,
): Promise<RefreshResult> {
  const k = key(refreshToken);
  forget(now());
  const remembered = recent.get(k);
  if (remembered) return { ok: true, pair: remembered.pair };
  const running = inFlight.get(k);
  if (running) return running;
  const started = exchange(refreshToken)
    .then((result) => {
      if (result.ok) recent.set(k, { pair: result.pair, until: now() + REMEMBER_MS });
      return result;
    })
    .finally(() => inFlight.delete(k));
  inFlight.set(k, started);
  return started;
}

/** For tests only. */
export function resetRefreshState(): void {
  inFlight.clear();
  recent.clear();
}
