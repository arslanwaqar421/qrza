/**
 * Tokens from account links, held in memory only until a screen uses them.
 *
 * They are never written to disk, never put in a route or its params, and
 * never logged; closing the app forgets them, and the mail's link still works
 * if the token wasn't used. Each screen clears its token once used, or once
 * the API says it is no good.
 *
 * An invitation (to a group or a workspace) can also be kept across signing
 * in: its screen asks to come back after sign-in, and the root layout takes
 * that wish once.
 */

import { useSyncExternalStore } from "react";

import type { InviteKind, LinkKind } from "./accountLinks";

export class PendingLinks {
  private tokens = new Map<LinkKind, string>();
  private listeners = new Set<() => void>();
  private resume: InviteKind | null = null;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private changed(): void {
    for (const listener of this.listeners) listener();
  }

  /** Hold the token a link brought in; a newer link of the same kind replaces it. */
  hold(kind: LinkKind, token: string | null): void {
    if (token === null) this.tokens.delete(kind);
    else this.tokens.set(kind, token);
    this.changed();
  }

  get(kind: LinkKind): string | null {
    return this.tokens.get(kind) ?? null;
  }

  /** Forget a token: when it was used, or the API refused it. */
  clear(kind: LinkKind, token?: string): void {
    if (token !== undefined && this.tokens.get(kind) !== token) return;
    if (!this.tokens.delete(kind)) return;
    if (kind === this.resume) this.resume = null;
    this.changed();
  }

  /** Come back to the held invitation of `kind` once signed in. */
  resumeInviteAfterSignIn(kind: InviteKind): void {
    this.resume = this.tokens.has(kind) ? kind : null;
  }

  /** The person came back without signing in: don't jump to the invitation later. */
  cancelInviteResume(): void {
    this.resume = null;
  }

  /** Once, after sign-in, the kind of invitation to open again, or null. */
  takeInviteResume(): InviteKind | null {
    const resume = this.resume !== null && this.tokens.has(this.resume) ? this.resume : null;
    this.resume = null;
    return resume;
  }
}

/** The app's one store. */
export const pendingLinks = new PendingLinks();

/** The token held for `kind`; re-renders when a new link arrives or it is cleared. */
export function useLinkToken(kind: LinkKind): string | null {
  const read = () => pendingLinks.get(kind);
  return useSyncExternalStore(pendingLinks.subscribe, read, read);
}
