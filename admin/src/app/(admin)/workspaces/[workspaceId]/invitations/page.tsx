"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { api } from "@/lib/client/api";
import { ROLE_LABEL } from "@/lib/client/labels";
import { canManageInvitations, canRevokeInvitation, invitableRoles } from "@/lib/client/permissions";
import type { CreatedInvitation, GrantableRole, Invitation } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

const STATUS_LABEL: Record<Invitation["status"], string> = {
  pending: "Pending",
  accepted: "Accepted",
  rejected: "Declined",
  revoked: "Revoked",
  expired: "Expired",
  exhausted: "Used up",
};

export default function InvitationsPage() {
  const { workspace } = useWorkspace();
  const allowed = canManageInvitations(workspace);
  const { load, reload } = useLoad<{ items: Invitation[] }>(
    allowed ? `/workspaces/${workspace.id}/invitations` : null,
  );
  const [created, setCreated] = useState<CreatedInvitation | null>(null);
  const [error, setError] = useState<unknown>(null);

  if (!allowed) {
    return (
      <p className="muted">
        {workspace.type === "personal"
          ? "A personal workspace takes no invitations."
          : "Only Owners and Admins manage invitations."}
      </p>
    );
  }

  async function revoke(invitation: Invitation) {
    const who = invitation.email ?? "this link";
    if (!window.confirm(`Revoke the invitation for ${who}?`)) return;
    setError(null);
    try {
      await api(`/workspaces/${workspace.id}/invitations/${invitation.id}/revoke`, { method: "POST" });
      reload();
    } catch (caught) {
      setError(caught);
    }
  }

  return (
    <section className="stack">
      {invitableRoles(workspace).length > 0 && (
        <CreateInvitation
          onCreated={(invitation) => {
            setCreated(invitation);
            reload();
          }}
        />
      )}
      {created && <NewToken invitation={created} onDone={() => setCreated(null)} />}
      {error !== null && <ErrorText error={error} />}
      <h2>Recent invitations</h2>
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.items.length === 0 ? (
          <p className="muted">No invitations yet.</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th>For</th>
                <th>Role</th>
                <th>Status</th>
                <th>Uses</th>
                <th>Expires</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {load.data.items.map((invitation) => (
                <tr key={invitation.id}>
                  <td>{invitation.email ?? "Anyone with the link"}</td>
                  <td>{ROLE_LABEL[invitation.role]}</td>
                  <td>{STATUS_LABEL[invitation.status]}</td>
                  <td>
                    {invitation.use_count}
                    {invitation.max_uses !== null && ` of ${invitation.max_uses}`}
                  </td>
                  <td>{new Date(invitation.expires_at).toLocaleDateString()}</td>
                  <td>
                    {canRevokeInvitation(workspace, invitation) && (
                      <button type="button" className="secondary" onClick={() => revoke(invitation)}>
                        Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
    </section>
  );
}

function CreateInvitation({ onCreated }: { onCreated: (invitation: CreatedInvitation) => void }) {
  const { workspace } = useWorkspace();
  const roles = invitableRoles(workspace);
  const [kind, setKind] = useState<"email" | "link">("email");
  // The API only takes an Admin link that can be used once, so links offer the
  // other roles; Admins are invited by email.
  const offered = kind === "link" ? roles.filter((role) => role !== "admin") : roles;
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const maxUses = String(form.get("max_uses") ?? "");
    const role = String(form.get("role")) as GrantableRole;
    const expiresInDays = Number(form.get("expires_in_days"));
    // A shareable link has its own endpoint; an email invitation is for one person.
    const [path, body] =
      kind === "link"
        ? [
            `/workspaces/${workspace.id}/invitation-links`,
            { role, expires_in_days: expiresInDays, ...(maxUses ? { max_uses: Number(maxUses) } : {}) },
          ]
        : [
            `/workspaces/${workspace.id}/invitations`,
            { kind, role, expires_in_days: expiresInDays, email: String(form.get("email") ?? "") },
          ];
    setBusy(true);
    setError(null);
    try {
      const created = await api<CreatedInvitation>(path, { method: "POST", body });
      formElement.reset();
      onCreated(created);
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="stack card" aria-label="Invite people">
      <h2>Invite people</h2>
      <fieldset className="row">
        <legend className="sr-only">Kind of invitation</legend>
        <label className="row">
          <input type="radio" name="kind" checked={kind === "email"} onChange={() => setKind("email")} />
          One person by email
        </label>
        <label className="row">
          <input type="radio" name="kind" checked={kind === "link"} onChange={() => setKind("link")} />
          A link anyone can use
        </label>
      </fieldset>
      {kind === "email" ? (
        <label>
          Email
          <input name="email" type="email" required maxLength={254} />
        </label>
      ) : (
        <label>
          Most people who can join (leave empty for no limit)
          <input name="max_uses" type="number" min={1} max={1000} />
        </label>
      )}
      <label>
        Role
        <select
          key={kind}
          name="role"
          defaultValue={offered.includes("member") ? "member" : offered[0]}
        >
          {offered.map((role) => (
            <option key={role} value={role}>
              {ROLE_LABEL[role]}
            </option>
          ))}
        </select>
      </label>
      <label>
        Expires after (days)
        <input name="expires_in_days" type="number" min={1} max={30} defaultValue={7} required />
      </label>
      {error !== null && <ErrorText error={error} />}
      <button type="submit" disabled={busy}>
        {busy ? "Creating…" : "Create invitation"}
      </button>
    </form>
  );
}

/**
 * The page that answers an invitation, with its token in the fragment, which
 * the browser never sends to a server (as in mailed links).
 */
function invitationLink(token: string): string {
  return `${window.location.origin}/invite#${new URLSearchParams({ token })}`;
}

/** The invitation's token, shown once: the API never returns it again. An email
 * invitation has been mailed too, so sharing it is optional. */
function NewToken({ invitation, onDone }: { invitation: CreatedInvitation; onDone: () => void }) {
  const [copied, setCopied] = useState<"link" | "code" | null>(null);
  const link = invitationLink(invitation.token);

  async function copy(what: "link" | "code") {
    try {
      await navigator.clipboard.writeText(what === "link" ? link : invitation.token);
      setCopied(what);
    } catch {
      setCopied(null);
    }
  }

  return (
    <div className="stack card" role="status">
      <p>
        {invitation.email
          ? `We've emailed the invitation to ${invitation.email}. You can also share it yourself, with this link or the code for the QRZA app.`
          : "Invitation created. Share the link, or the code for the QRZA app."}{" "}
        They won&apos;t be shown again.
      </p>
      <code className="token">{link}</code>
      <div className="row">
        <button type="button" onClick={() => copy("link")}>
          {copied === "link" ? "Copied" : "Copy link"}
        </button>
        <button type="button" className="secondary" onClick={() => copy("code")}>
          {copied === "code" ? "Copied" : "Copy code"}
        </button>
        <button type="button" className="secondary" onClick={onDone}>
          Done
        </button>
      </div>
    </div>
  );
}
