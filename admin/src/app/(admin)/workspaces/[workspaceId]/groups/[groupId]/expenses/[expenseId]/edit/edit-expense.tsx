"use client";

import { useParams } from "next/navigation";

import { ErrorText } from "@/components/error-text";
import { PageLoading } from "@/components/loading";
import { BackLink } from "@/components/page-head";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { isUuid } from "@/lib/client/ids";
import { canChangeExpense } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { Expense } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

import { ExpenseForm } from "../../expense-form";

export function EditExpense() {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const account = useAccount();
  const canRecord = useCanRecordExpense();
  const { expenseId } = useParams<{ expenseId: string }>();
  const valid = isUuid(expenseId);
  const { load, answers } = useLoad<Expense>(
    valid && canRecord ? `/workspaces/${workspace.id}/expenses/${expenseId}` : null,
  );

  if (!valid) return <p className="fail">That expense doesn&apos;t exist.</p>;
  if (!canRecord) return <p className="muted">You can&apos;t change expenses in this group.</p>;
  if (load.state === "loading") return <PageLoading />;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  const expense = load.data;
  if (expense.group_id !== group.id) return <p className="fail">That expense doesn&apos;t exist.</p>;
  if (!canChangeExpense(workspace, expense, account.id)) {
    return <p className="muted">You can&apos;t change this expense.</p>;
  }
  return (
    <section className="stack form">
      <BackLink href={`/workspaces/${workspace.id}/groups/${group.id}/expenses/${expense.id}`}>
        Back to {expense.title}
      </BackLink>
      <h1>Edit {expense.title}</h1>
      {/* The page stays mounted between visits (cacheComponents keeps it in a hidden Activity
          boundary) and the expense is read again on each one: a newer revision remounts the
          form, so its values and the If-Match it sends both come from that revision. Each
          read remounts it too, so an edit left unsaved on an earlier visit is not shown
          again (and then saved unnoticed). */}
      <ExpenseForm key={`${expense.id}:${expense.revision_no}:${answers}`} expense={expense} userId={account.id} />
    </section>
  );
}
