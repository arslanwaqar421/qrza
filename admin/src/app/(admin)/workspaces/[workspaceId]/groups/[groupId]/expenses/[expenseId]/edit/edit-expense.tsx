"use client";

import { useParams } from "next/navigation";

import { ErrorText } from "@/components/error-text";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { canChangeExpense } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { Expense } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

import { ExpenseForm } from "../../expense-form";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function EditExpense() {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const account = useAccount();
  const canRecord = useCanRecordExpense();
  const { expenseId } = useParams<{ expenseId: string }>();
  const valid = UUID.test(expenseId);
  const { load } = useLoad<Expense>(valid && canRecord ? `/workspaces/${workspace.id}/expenses/${expenseId}` : null);

  if (!valid) return <p className="fail">That expense doesn&apos;t exist.</p>;
  if (!canRecord) return <p className="muted">You can&apos;t change expenses in this group.</p>;
  if (load.state === "loading") return <p className="muted">Loading…</p>;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  const expense = load.data;
  if (expense.group_id !== group.id) return <p className="fail">That expense doesn&apos;t exist.</p>;
  if (!canChangeExpense(workspace, expense, account.id)) {
    return <p className="muted">You can&apos;t change this expense.</p>;
  }
  return (
    <section className="stack">
      <h3>Edit {expense.title}</h3>
      <ExpenseForm expense={expense} userId={account.id} />
    </section>
  );
}
