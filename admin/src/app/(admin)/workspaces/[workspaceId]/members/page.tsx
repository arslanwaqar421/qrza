"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { PageHead } from "@/components/page-head";
import { Named } from "@/components/picture";
import { ShowMore } from "@/components/show-more";
import { useAllPages } from "@/lib/client/all-pages";
import { api } from "@/lib/client/api";
import { localDate } from "@/lib/client/dates";
import { dialogs } from "@/lib/client/dialogs";
import { ROLE_LABEL } from "@/lib/client/labels";
import { canLeaveWorkspace, canManageInvitations, canRemoveMember, grantableRoles } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { Member, WorkspaceRole } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

import { OwnershipOffer } from "../ownership";

export default function MembersPage() {
  const { workspace } = useWorkspace();
  const account = useAccount();
  // Read again when the user's role changes (accepting ownership changes two roles).
  const list = useCursorList<Member>(`/workspaces/${workspace.id}/members?limit=100`, workspace.role);
  const { load, items } = list;
  // Every member, for the ownership offer's choice of new owner (only an
  // organization's Owner sees the offer).
  const offering = workspace.type === "organization" && workspace.role === "owner";
  const everyone = useAllPages<Member>(offering ? `/workspaces/${workspace.id}/members` : null, workspace.role);
  const reload = () => {
    list.reload();
    everyone.reload();
  };
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);

  async function act(memberId: string, call: () => Promise<unknown>) {
    setBusy(memberId);
    setError(null);
    try {
      await call();
      reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  const changeRole = (member: Member, role: WorkspaceRole) =>
    act(member.id, () =>
      api(`/workspaces/${workspace.id}/members/${member.id}`, { method: "PATCH", body: { role } }),
    );

  const remove = async (member: Member) => {
    const sure = await dialogs.confirm({
      title: `Remove ${member.display_name}?`,
      text: `They will lose access to ${workspace.name}. Past expenses stay as they are.`,
      action: "Remove",
      stop: true,
    });
    if (!sure) return;
    void act(member.id, () =>
      api(`/workspaces/${workspace.id}/members/${member.id}`, { method: "DELETE" }),
    );
  };

  return (
    <section className="stack">
      <PageHead title="Members">
        {canManageInvitations(workspace) && (
          <Link className="button" href={`/workspaces/${workspace.id}/invitations`}>
            Invite people
          </Link>
        )}
      </PageHead>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" && (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Role</th>
                <th>Joined</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((member) => {
                const self = member.id === account.id;
                const roles = self ? [] : grantableRoles(workspace, member.role);
                const removable = !self && canRemoveMember(workspace, member.role);
                return (
                  <tr key={member.id}>
                    <td>
                      <Named name={member.display_name} id={member.avatar_id} kind="person" size={2.25}>
                        {member.display_name}
                        {self && <span className="muted"> (you)</span>}
                      </Named>
                    </td>
                    <td>
                      {roles.length > 0 ? (
                        <select
                          aria-label={`Role of ${member.display_name}`}
                          value={member.role}
                          disabled={busy === member.id}
                          onChange={(event) => changeRole(member, event.target.value as WorkspaceRole)}
                        >
                          {roles.includes(member.role) ? null : (
                            <option value={member.role}>{ROLE_LABEL[member.role]}</option>
                          )}
                          {roles.map((role) => (
                            <option key={role} value={role}>
                              {ROLE_LABEL[role]}
                            </option>
                          ))}
                        </select>
                      ) : (
                        ROLE_LABEL[member.role]
                      )}
                    </td>
                    <td>{localDate(member.joined_at)}</td>
                    <td>
                      {removable && (
                        <button
                          type="button"
                          className="link"
                          aria-label={`Remove ${member.display_name}`}
                          disabled={busy === member.id}
                          onClick={() => remove(member)}
                        >
                          Remove
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <ShowMore list={list} />
      <OwnershipOffer members={everyone.load} membersRead={everyone.answers} />
      {canLeaveWorkspace(workspace) && <LeaveWorkspace />}
    </section>
  );
}

function LeaveWorkspace() {
  const { workspace } = useWorkspace();
  const router = useRouter();
  const [error, setError] = useState<unknown>(null);

  async function leave() {
    const sure = await dialogs.confirm({
      title: `Leave ${workspace.name}?`,
      text: "You'll need a new invitation to come back.",
      action: "Leave workspace",
      stop: true,
    });
    if (!sure) return;
    setError(null);
    try {
      await api(`/workspaces/${workspace.id}/leave`, { method: "POST" });
      router.replace("/");
    } catch (caught) {
      setError(caught);
    }
  }

  return (
    <div className="stack">
      {error !== null && <ErrorText error={error} />}
      <button type="button" className="secondary" onClick={leave}>
        Leave workspace
      </button>
    </div>
  );
}
