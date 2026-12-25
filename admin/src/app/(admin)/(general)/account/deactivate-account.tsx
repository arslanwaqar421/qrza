"use client";

import { CloseAccount } from "./close-account";

/** Take a break: nothing is erased, and signing in again brings the account back. */
export function DeactivateAccount() {
  return (
    <CloseAccount
      title="Deactivate account"
      path="/me/deactivate"
      open="Deactivate account"
      question="Deactivate your account now?"
      confirm="Deactivate my account"
      closed="deactivated"
    >
      <p className="muted">
        Take a break. You&apos;re signed out on every device and nobody can add you to new expenses. Nothing is
        erased: sign in again whenever you like to reactivate it.
      </p>
    </CloseAccount>
  );
}
