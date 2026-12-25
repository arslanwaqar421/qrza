"use client";

import { useParams } from "next/navigation";

import { ErrorText } from "@/components/error-text";
import { PageLoading } from "@/components/loading";
import { BackLink } from "@/components/page-head";
import { useCanRecordExpense, useGroup } from "@/lib/client/group";
import { isUuid } from "@/lib/client/ids";
import { canEditRecurring } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { RecurringExpense } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

import { ExpenseForm } from "../../../expenses/expense-form";

export function EditRecurring() {
  const { workspace } = useWorkspace();
  const { group } = useGroup();
  const account = useAccount();
  const canRecord = useCanRecordExpense();
  const { recurringId } = useParams<{ recurringId: string }>();
  const valid = isUuid(recurringId);
  const { load, answers } = useLoad<RecurringExpense>(
    valid && canRecord ? `/workspaces/${workspace.id}/recurring-expenses/${recurringId}` : null,
  );
  const missing = <p className="fail">That recurring expense doesn&apos;t exist.</p>;

  if (!valid) return missing;
  if (!canRecord) return <p className="muted">You can&apos;t change expenses in this group.</p>;
  if (load.state === "loading") return <PageLoading />;
  if (load.state === "failed") return <ErrorText error={load.error} />;
  const item = load.data;
  if (item.group_id !== group.id) return missing;
  if (!canEditRecurring(workspace, item, account.id)) {
    return <p className="muted">You can&apos;t change this recurring expense.</p>;
  }
  return (
    <section className="stack form">
      <BackLink href={`/workspaces/${workspace.id}/groups/${group.id}/recurring`}>Recurring expenses</BackLink>
      <h1>Edit {item.template.title}</h1>
      {/* As on the expense edit page: each read remounts the form, so its values and the
          If-Match it sends come from the same version. */}
      <ExpenseForm key={`${item.id}:${item.version}:${answers}`} recurring={item} userId={account.id} />
    </section>
  );
}
