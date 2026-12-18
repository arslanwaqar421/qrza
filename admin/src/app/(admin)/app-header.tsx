"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { signOut } from "@/lib/client/api";
import { useAccount } from "@/lib/client/session";

export function AppHeader() {
  const account = useAccount();
  const router = useRouter();
  const [busy, setBusy] = useState(false);

  async function handleSignOut() {
    setBusy(true);
    try {
      await signOut();
    } finally {
      router.replace("/sign-in");
    }
  }

  return (
    <header className="app-header">
      <Link href="/" className="brand">
        QRZA Admin
      </Link>
      <span className="muted">{account.display_name}</span>
      <button type="button" onClick={handleSignOut} disabled={busy} className="secondary">
        Sign out
      </button>
    </header>
  );
}
