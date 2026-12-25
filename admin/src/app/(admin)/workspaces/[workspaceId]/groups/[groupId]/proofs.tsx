"use client";

import { useState } from "react";

import { AttachmentList, UploadButton } from "@/components/attachments";
import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { checkFile, uploadAndAttach } from "@/lib/client/files";
import { useCanRecordExpense, useGroup, useParticipantNames } from "@/lib/client/group";
import { canAddProof } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { Settlement, SettlementDetail } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/**
 * The payment proofs of one settlement: thumbnails, and Add proof for its payer
 * or recipient. It reads the settlement only once it is shown. There is no
 * remove action: proofs are never detached (decisions.md 2026-12-21, item 15).
 */
export function Proofs({ settlement }: { settlement: Pick<Settlement, "id" | "status" | "payer" | "recipient"> }) {
  const { workspace } = useWorkspace();
  const { oversight, readQuery } = useGroup();
  const account = useAccount();
  const names = useParticipantNames();
  const canWrite = useCanRecordExpense();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const path = `/workspaces/${workspace.id}/settlements/${settlement.id}`;
  const { load, reload } = useLoad<SettlementDetail>(`${path}${readQuery}`);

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
      await uploadAndAttach(workspace.id, "settlement_proof", `${path}/attachments`, file);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
      // Show what is attached now, also after a refusal (the payment may have changed).
      reload();
    }
  }

  return (
    <section className="stack" aria-label="Proofs">
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <>
          <AttachmentList
            noun="Proof"
            workspaceId={workspace.id}
            attachments={load.data.attachments}
            oversight={oversight}
            nameOf={(id) => names?.get(id) ?? "a former member"}
          />
          {canWrite && canAddProof(workspace, load.data, load.data.attachments.length, account.id) && (
            <UploadButton label="Add proof" onFile={add} busy={busy} />
          )}
        </>
      )}
      {error !== null && <ErrorText error={error} />}
    </section>
  );
}
