"use client";

import { BackLink } from "@/components/page-head";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { useAccount } from "@/lib/client/session";
import { useWorkspace } from "@/lib/client/workspace";

import { ExpenseForm } from "../expense-form";

export function NewExpense() {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const account = useAccount();
  if (!useCanRecordExpense()) return <p className="muted">You can&apos;t add expenses to this group.</p>;
  return (
    <section className="stack form">
      <BackLink href={`/workspaces/${workspace.id}/groups/${group.id}`}>Back to {group.name}</BackLink>
      <h1>Add an expense</h1>
      {/* This page stays mounted between visits (cacheComponents keeps it in a hidden Activity
          boundary), so ExpenseForm empties itself after a successful create. */}
      <ExpenseForm userId={account.id} />
    </section>
  );
}
