"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { ShowMore } from "@/components/show-more";
import { api, ApiError } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";
import { useCanManageGroup, useGroup } from "@/lib/client/group";
import { canInviteToGroup, seesGroupInvitations } from "@/lib/client/permissions";
import type { GroupInvitation } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

const STATUS_LABEL: Record<GroupInvitation["status"], string> = {
  pending: "Pending",
  accepted: "Accepted",
  rejected: "Declined",
  revoked: "Revoked",
  expired: "Expired",
};

const PAGE_SIZE = 50;

/** Only a pending or expired invitation has an expiry worth showing. */
function expiresLabel(invitation: GroupInvitation): string {
  return invitation.status === "pending" || invitation.status === "expired"
    ? new Date(invitation.expires_at).toLocaleDateString()
    : "—";
}

/**
 * Invitations to this one group for people outside the workspace (backend
 * groups/api/invitations.py). Its managers invite an email, see the group's
 * invitations and revoke a pending one; the link with the token goes to the
 * invitee by mail only, never to this page. A manager of an archived group
 * still reads the list but changes nothing.
 */
export function GroupInvitations() {
  const { workspace } = useWorkspace();
  const { group, oversight } = useGroup();
  const manage = useCanManageGroup();
  const shown = !oversight && group.is_manager && seesGroupInvitations(workspace);
  const invite = canInviteToGroup(workspace, manage);
  const base = `/workspaces/${workspace.id}/groups/${group.id}/invitations`;
  const list = useCursorList<GroupInvitation>(shown ? `${base}?limit=${PAGE_SIZE}` : null);
  const { load, reload, items } = list;
  const [error, setError] = useState<unknown>(null);
  const [sent, setSent] = useState<string | null>(null);

  if (!shown) return null;

  async function revoke(invitation: GroupInvitation) {
    const sure = await dialogs.confirm({
      title: "Take back the invitation?",
      text: `The link sent to ${invitation.email} stops working.`,
      action: "Revoke",
      stop: true,
    });
    if (!sure) return;
    setError(null);
    setSent(null);
    try {
      await api(`${base}/${invitation.id}`, { method: "DELETE" });
    } catch (caught) {
      setError(caught);
    }
    // Also after a refusal: it may have been answered or revoked meanwhile.
    reload();
  }

  return (
    <section className="stack">
      <h2>People from outside the workspace</h2>
      {invite && (
        <InviteForm
          url={base}
          onSending={() => setSent(null)}
          onSent={(email) => {
            setError(null);
            setSent(email);
            reload();
          }}
        />
      )}
      {sent !== null && <p className="ok">Invitation sent to {sent}.</p>}
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (items.length === 0 ? (
          <p className="muted">No one from outside the workspace has been invited.</p>
        ) : (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Email</th>
                  <th>Status</th>
                  <th>Expires</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((invitation) => (
                  <tr key={invitation.id}>
                    <td>{invitation.email}</td>
                    <td>{STATUS_LABEL[invitation.status]}</td>
                    <td>{expiresLabel(invitation)}</td>
                    <td>
                      {invite && invitation.status === "pending" && (
                        <button type="button" className="link" onClick={() => revoke(invitation)}>
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
      <ShowMore list={list} />
    </section>
  );
}

function InviteForm({
  url,
  onSending,
  onSent,
}: {
  url: string;
  onSending: () => void;
  onSent: (email: string) => void;
}) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const email = String(new FormData(formElement).get("email") ?? "").trim();
    if (!email) return;
    setBusy(true);
    setError(null);
    onSending();
    try {
      const created = await api<GroupInvitation>(url, { method: "POST", body: { email } });
      formElement.reset();
      onSent(created.email);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  // The shared message for this code speaks to the invitee; here the manager reads it.
  const memberEmail = error instanceof ApiError && error.code === "already_workspace_member";

  return (
    <form onSubmit={submit} className="row" aria-label="Invite to group">
      <label>
        Invite by email
        <input name="email" type="email" required maxLength={254} autoComplete="off" />
      </label>
      <button type="submit" disabled={busy}>
        {busy ? "Sending…" : "Send invitation"}
      </button>
      {memberEmail ? (
        <p role="alert" className="fail">
          That email belongs to a member of this workspace. Add them as a participant instead.
        </p>
      ) : (
        error !== null && <ErrorText error={error} />
      )}
    </form>
  );
}
