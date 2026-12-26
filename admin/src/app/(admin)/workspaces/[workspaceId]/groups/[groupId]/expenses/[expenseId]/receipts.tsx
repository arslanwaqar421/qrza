"use client";

import { useState } from "react";

import { AttachmentList, UploadButton } from "@/components/attachments";
import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import { checkFile, uploadAndAttach } from "@/lib/client/files";
import { useGroup, useParticipantNames } from "@/lib/client/group";
import { canAttachReceipt, canRemoveReceipt } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { Attachment, Expense } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

/** The receipts of an expense: thumbnails, Add receipt and Remove, as far as the user may. */
export function Receipts({ expense, onChanged }: { expense: Expense; onChanged: () => void }) {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  const account = useAccount();
  const names = useParticipantNames();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const path = `/workspaces/${workspace.id}/expenses/${expense.id}/attachments`;
  const writable = !oversight && group.status === "active";
  const mayAttach = writable && canAttachReceipt(workspace, expense, account.id);

  async function add(file: File) {
    setError(null);
    try {
      checkFile(file);
    } catch (caught) {
      setError(caught);
      return;
    }
    setBusy(true);
    try {
      await uploadAndAttach(workspace.id, "expense_receipt", path, file);
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  async function remove(attachment: Attachment) {
    const sure = await dialogs.confirm({
      title: "Remove this receipt?",
      text: "It is taken off the expense.",
      action: "Remove",
      stop: true,
    });
    if (!sure) return;
    setBusy(true);
    setError(null);
    try {
      await api<void>(`${path}/${attachment.file_id}`, { method: "DELETE" });
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="stack" aria-label="Receipts">
      <h2>Receipts</h2>
      <AttachmentList
        workspaceId={workspace.id}
        attachments={expense.attachments}
        oversight={oversight}
        nameOf={(id) => names?.get(id) ?? "a former member"}
        canRemove={(attachment) => writable && canRemoveReceipt(workspace, expense, attachment, account.id)}
        onRemove={remove}
        busy={busy}
      />
      {mayAttach && <UploadButton label="Add receipt" onFile={add} busy={busy} />}
      {error !== null && <ErrorText error={error} />}
    </section>
  );
}
