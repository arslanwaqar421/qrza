"use client";

import { useAccount } from "@/lib/client/session";

import { SharedWithYou } from "./shared-with-you";
import { WorkspaceList } from "./workspace-list";

export default function Home() {
  const account = useAccount();
  return (
    <>
      <h1>Welcome, {account.display_name}</h1>
      <SharedWithYou />
      <WorkspaceList />
    </>
  );
}
