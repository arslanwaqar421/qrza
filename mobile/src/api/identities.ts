/**
 * Linked sign-in providers (API spec 5.1, `/auth/identities`). Google only.
 * The ID token and nonce are request bodies, never logged or put in a URL.
 */

import { session } from "../auth/session";

export type Identity = {
  provider: string;
  provider_email: string | null;
  linked_at: string;
};

export type Identities = { items: Identity[]; has_password: boolean };

export function getIdentities(signal?: AbortSignal): Promise<Identities> {
  return session.authorized<Identities>("/auth/identities", { signal });
}

export function linkGoogle(idToken: string, nonce: string): Promise<Identity> {
  return session.authorized<Identity>("/auth/identities", {
    method: "POST",
    body: { provider: "google", id_token: idToken, nonce },
  });
}

export function unlinkGoogle(): Promise<void> {
  return session.authorized<void>("/auth/identities/google", { method: "DELETE" });
}
