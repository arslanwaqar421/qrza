/** {ws}/ownership-transfers: the Owner offers the workspace to a member, who accepts or declines. */

import { session } from "../auth/session";
import { segment } from "./http";
import type { Workspace } from "./workspaces";

export type TransferPerson = { id: string; display_name: string | null };

export type OwnershipTransfer = {
  id: string;
  workspace_id: string;
  from_user: TransferPerson;
  to_user: TransferPerson;
  status: "pending" | "accepted" | "declined" | "cancelled" | "expired";
  expires_at: string;
  created_at: string;
  responded_at: string | null;
};

const base = (workspaceId: string) => `/workspaces/${segment(workspaceId)}/ownership-transfers`;

export function offerOwnership(workspaceId: string, toUserId: string): Promise<OwnershipTransfer> {
  return session.authorized<OwnershipTransfer>(base(workspaceId), {
    method: "POST",
    body: { to_user_id: toUserId },
  });
}

/** The pending offer; null unless the signed-in person is the Owner or its target. */
export async function getPendingTransfer(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<OwnershipTransfer | null> {
  const answer = await session.authorized<{ transfer: OwnershipTransfer | null }>(
    `${base(workspaceId)}/pending`,
    { signal },
  );
  return answer.transfer;
}

function respond(
  workspaceId: string,
  transferId: string,
  action: "accept" | "decline" | "cancel",
): Promise<OwnershipTransfer> {
  return session.authorized<OwnershipTransfer>(
    `${base(workspaceId)}/${segment(transferId)}/${action}`,
    { method: "POST" },
  );
}

export const acceptTransfer = (workspaceId: string, transferId: string) =>
  respond(workspaceId, transferId, "accept");

export const declineTransfer = (workspaceId: string, transferId: string) =>
  respond(workspaceId, transferId, "decline");

export const cancelTransfer = (workspaceId: string, transferId: string) =>
  respond(workspaceId, transferId, "cancel");

export function personName(person: TransferPerson): string {
  return person.display_name ?? "A former member";
}

// Used only to decide what to offer; the server still decides.

export function canOfferOwnership(workspace: Workspace): boolean {
  return (
    workspace.status === "active" && workspace.type === "organization" && workspace.role === "owner"
  );
}

export function mayBeOfferedOwnership(workspace: Workspace): boolean {
  return workspace.type === "organization" && workspace.role !== "owner";
}

/** An archived workspace's offer can only be declined or cancelled. */
export function canAcceptOwnership(workspace: Workspace): boolean {
  return workspace.status === "active";
}
