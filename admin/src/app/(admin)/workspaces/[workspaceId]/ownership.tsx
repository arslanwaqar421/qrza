"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { api, ApiError } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import { canAcceptOwnership, canOfferOwnership, mayBeOfferedOwnership } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { Member, OwnershipTransfer, PendingTransfer, TransferPerson } from "@/lib/client/types";
import { useLoad, type Load } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

function personName(person: TransferPerson): string {
  return person.display_name ?? "A former member";
}

function expiry(transfer: OwnershipTransfer): string {
  return new Date(transfer.expires_at).toLocaleDateString();
}

function pendingPath(workspaceId: string): string {
  return `/workspaces/${workspaceId}/ownership-transfers/pending`;
}

/** The offer was answered, cancelled, ended or expired meanwhile: read it again. */
function offerGone(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 404 || error.status === 409);
}

/**
 * The Owner's side of an ownership transfer (backend membership transfers): offer
 * ownership to another active member, or cancel the pending offer. Accepting is
 * the target's step (OwnershipOfferNotice). ``members`` is every active and
 * former member (``useAllPages``); each new answer to it reads the pending offer again,
 * since removing the member it was made to ends it.
 */
export function OwnershipOffer({ members, membersRead }: { members: Load<Member[]>; membersRead: number }) {
  const { workspace } = useWorkspace();
  const account = useAccount();
  const shown = workspace.type === "organization" && workspace.role === "owner";
  // Read once per answer to the member list, so not before the first one.
  const ready = shown && members.state !== "loading";
  const { load, reload } = useLoad<PendingTransfer>(ready ? pendingPath(workspace.id) : null, membersRead);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (!shown) return null;
  const pending = load.state === "ready" ? load.data.transfer : null;
  // An archived workspace takes no new offer; its pending one can still be cancelled.
  if (!canOfferOwnership(workspace) && pending === null) return null;

  async function run(call: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await call();
      reload();
    } catch (caught) {
      setError(caught);
      if (offerGone(caught)) reload();
    } finally {
      setBusy(false);
    }
  }

  const offer = async (member: Member) => {
    const sure = await dialogs.confirm({
      title: `Offer ownership to ${member.display_name}?`,
      text: `When they accept, they become the Owner of ${workspace.name} and you become an Admin.`,
      action: "Offer ownership",
      stop: true,
    });
    if (!sure) return;
    void run(() =>
      api<OwnershipTransfer>(`/workspaces/${workspace.id}/ownership-transfers`, {
        method: "POST",
        body: { to_user_id: member.id },
      }),
    );
  };

  const cancel = async (transfer: OwnershipTransfer) => {
    const sure = await dialogs.confirm({
      title: "Cancel the ownership offer?",
      text: `${personName(transfer.to_user)} can no longer accept it.`,
      action: "Cancel offer",
      dismiss: "Keep it",
      stop: true,
    });
    if (!sure) return;
    void run(() =>
      api<OwnershipTransfer>(`/workspaces/${workspace.id}/ownership-transfers/${transfer.id}/cancel`, {
        method: "POST",
      }),
    );
  };

  const others =
    members.state === "ready" ? members.data.filter((m) => m.status === "active" && m.id !== account.id) : null;

  return (
    <section className="stack card" aria-label="Transfer ownership">
      <h2>Transfer ownership</h2>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {pending !== null && (
        <>
          <p>
            You offered ownership to {personName(pending.to_user)}. The offer expires on {expiry(pending)}.
          </p>
          {pending.from_user.id === account.id && (
            <div className="row">
              <button type="button" className="secondary" disabled={busy} onClick={() => cancel(pending)}>
                Cancel offer
              </button>
            </div>
          )}
        </>
      )}
      {load.state === "ready" && pending === null && others !== null && (
        <OfferForm candidates={others} busy={busy} onOffer={offer} />
      )}
      {load.state === "ready" && pending === null && members.state === "failed" && (
        <p className="muted">The member list can&apos;t be read right now, so no new owner can be chosen.</p>
      )}
    </section>
  );
}

function OfferForm({
  candidates,
  busy,
  onOffer,
}: {
  candidates: Member[];
  busy: boolean;
  onOffer: (member: Member) => void;
}) {
  if (candidates.length === 0) {
    return <p className="muted">Ownership can only go to another member. Invite someone first.</p>;
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const userId = String(new FormData(event.currentTarget).get("to_user_id") ?? "");
    const member = candidates.find((m) => m.id === userId);
    if (member) onOffer(member);
  }

  return (
    <form onSubmit={submit} className="stack" aria-label="Offer ownership">
      <p className="muted">
        The member you choose becomes the Owner once they accept, and you become an Admin. The offer lasts 7 days.
      </p>
      <label>
        New owner
        <select name="to_user_id" defaultValue="" required>
          <option value="" disabled>
            Choose a member
          </option>
          {candidates.map((member) => (
            <option key={member.id} value={member.id}>
              {member.display_name}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" disabled={busy}>
        Offer ownership
      </button>
    </form>
  );
}

/**
 * Shown on every page of the workspace to the person a pending ownership offer
 * is for: accept it (only while the workspace is active) or decline it.
 * Nothing shows while the offer loads, or if it can't be read: the offer stays
 * pending and shows again on the next visit.
 */
export function OwnershipOfferNotice() {
  const { workspace, reload: reloadWorkspace } = useWorkspace();
  const account = useAccount();
  const shown = mayBeOfferedOwnership(workspace);
  const { load, reload } = useLoad<PendingTransfer>(shown ? pendingPath(workspace.id) : null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (!shown || load.state !== "ready") return null;
  const transfer = load.data.transfer;
  if (transfer === null || transfer.to_user.id !== account.id) return null;
  const from = personName(transfer.from_user);

  async function respond(action: "accept" | "decline") {
    if (transfer === null) return;
    const sure = await dialogs.confirm(
      action === "accept"
        ? {
            title: `Become the Owner of ${workspace.name}?`,
            text: `${from} becomes an Admin.`,
            action: "Accept ownership",
          }
        : {
            title: `Decline ownership of ${workspace.name}?`,
            text: `${from} stays the Owner.`,
            action: "Decline",
            stop: true,
          },
    );
    if (!sure) return;
    setBusy(true);
    setError(null);
    try {
      await api<OwnershipTransfer>(
        `/workspaces/${workspace.id}/ownership-transfers/${transfer.id}/${action}`,
        { method: "POST" },
      );
    } catch (caught) {
      setError(caught);
      setBusy(false);
      // A closed offer leaves the page instead of offering buttons that can only fail.
      if (offerGone(caught)) reload();
      return;
    }
    setBusy(false);
    reload();
    // Accepting changes the user's role, and with it what every page offers.
    if (action === "accept") reloadWorkspace();
  }

  return (
    <section className="stack card" aria-label="Ownership offer">
      <p>
        {from} offered you ownership of {workspace.name}. If you accept, you become the Owner and {from} becomes an
        Admin. The offer expires on {expiry(transfer)}.
      </p>
      {error !== null && <ErrorText error={error} />}
      <div className="row">
        {canAcceptOwnership(workspace) && (
          <button type="button" disabled={busy} onClick={() => respond("accept")}>
            Accept ownership
          </button>
        )}
        <button type="button" className="secondary" disabled={busy} onClick={() => respond("decline")}>
          Decline
        </button>
      </div>
    </section>
  );
}
