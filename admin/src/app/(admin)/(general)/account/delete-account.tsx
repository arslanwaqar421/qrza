"use client";

import { CloseAccount } from "./close-account";

/** Ask for the account to be deleted in 30 days. */
export function DeleteAccount() {
  return (
    <CloseAccount
      title="Delete account"
      path="/me/deletion-request"
      open="Request deletion"
      question="Delete your account in 30 days?"
      confirm="Yes, delete my account"
      closed="deletion"
    >
      <ul className="muted bullets">
        <li>You&apos;re signed out on every device right away.</li>
        <li>You have 30 days to change your mind: sign in again to cancel.</li>
        <li>
          After that your name becomes &ldquo;Deleted user&rdquo;, and your contact details and payment accounts are
          erased for good.
        </li>
        <li>Shared expenses, debts and payments stay for the other people.</li>
      </ul>
    </CloseAccount>
  );
}
