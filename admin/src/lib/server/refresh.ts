import { createHash } from "node:crypto";

import type { TokenPair } from "./cookies";

type RefreshResult = { ok: true; pair: TokenPair } | { ok: false };

/**
 * The API keeps no grace window for refresh tokens: a second use of one revokes
 * the whole session. Two tabs (or two parallel requests) refreshing at the same
 * moment would sign the user out. So refreshes are single-flight per token in
 * this process, and a fresh result is remembered briefly, keyed by a hash of the
 * old token, for callers that arrive just after it was used.
 */
const REMEMBER_MS = 30_000;

const inFlight = new Map<string, Promise<RefreshResult>>();
const recent = new Map<string, { result: RefreshResult; until: number }>();

function key(refreshToken: string): string {
  return createHash("sha256").update(refreshToken).digest("hex");
}

function forget(now: number): void {
  for (const [k, entry] of recent) if (entry.until <= now) recent.delete(k);
}

export async function refreshOnce(
  refreshToken: string,
  exchange: (token: string) => Promise<RefreshResult>,
  now: () => number = Date.now,
): Promise<RefreshResult> {
  const k = key(refreshToken);
  forget(now());
  const remembered = recent.get(k);
  if (remembered) return remembered.result;
  const running = inFlight.get(k);
  if (running) return running;
  const started = exchange(refreshToken)
    .catch((): RefreshResult => ({ ok: false }))
    .then((result) => {
      recent.set(k, { result, until: now() + REMEMBER_MS });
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
