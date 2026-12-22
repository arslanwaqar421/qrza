"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { describeError, signOut } from "@/lib/client/api";
import { unreadText, useUnread } from "@/lib/client/notifications";
import { useAccount } from "@/lib/client/session";

export function AppHeader() {
  const account = useAccount();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSignOut() {
    setBusy(true);
    setError(null);
    try {
      await signOut();
    } catch (caught) {
      setError(`Sign-out failed. ${describeError(caught)}`);
      setBusy(false);
      return;
    }
    router.replace("/sign-in");
  }

  return (
    <header className="app-header">
      <Link href="/" className="brand">
        QRZA Admin
      </Link>
      <NotificationsLink />
      <Link href="/account" className="muted">
        {account.display_name}
      </Link>
      <button type="button" onClick={handleSignOut} disabled={busy} className="secondary">
        Sign out
      </button>
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
    </header>
  );
}

/** The inbox link, with the unread count when there is one. */
function NotificationsLink() {
  const { load } = useUnread();
  const unread = unreadText(load.state === "ready" ? load.data : undefined);
  return (
    <Link href="/notifications" aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}>
      Notifications
      {unread && (
        <span className="badge" aria-hidden="true">
          {unread}
        </span>
      )}
    </Link>
  );
}
