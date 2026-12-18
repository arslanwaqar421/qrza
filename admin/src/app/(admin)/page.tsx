"use client";

import { useAccount } from "@/lib/client/session";

export default function Home() {
  const account = useAccount();
  return (
    <>
      <h1>Welcome, {account.display_name}</h1>
      <p className="muted">
        Workspace administration: members, roles, groups, expense oversight, settlement policy,
        audit and reports. Screens arrive with the API endpoints they use.
      </p>
    </>
  );
}
