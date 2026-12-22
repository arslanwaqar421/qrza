/**
 * Re-authentication: the password again, for reads that need a recent
 * sign-in. It starts a new sign-in that replaces the current one (the API
 * counts "recent" from when a sign-in began); the replaced one ends at the
 * API, which drops its push device, so push registers again for the new one
 * once that is done (quietly: only if allowed before).
 */

import { enablePush } from "../notifications/push";
import { session } from "./session";

export async function confirmPassword(password: string): Promise<void> {
  await session.reauthenticate(password);
  void session.lastRevoke.then(() => enablePush({ ask: false }));
}
