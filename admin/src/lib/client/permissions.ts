import type {
  Debt,
  DebtSettlement,
  Expense,
  RecurringExpense,
  Workspace,
  WorkspaceAccess,
  WorkspaceRole,
} from "./types";

/**
 * What the UI offers to whom (API Specification, section 3.2). These only hide
 * buttons; the API and the database decide, and the UI shows their refusals.
 */
const ADMINS: readonly WorkspaceAccess[] = ["owner", "admin"];

function active(workspace: Workspace): boolean {
  return workspace.status === "active";
}

/**
 * Someone in a group who is no member of its workspace: they add expenses, record
 * payments, comment and attach files there, and change nothing of the workspace's.
 */
export function isGuest(workspace: Workspace): boolean {
  return workspace.role === "external";
}

export function canEditWorkspace(workspace: Workspace): boolean {
  return active(workspace) && ADMINS.includes(workspace.role);
}

/** Only an organization workspace can be archived; a personal one cannot. */
export function canArchiveWorkspace(workspace: Workspace): boolean {
  return active(workspace) && workspace.type === "organization" && workspace.role === "owner";
}

/** Only the Owner restores an archived organization workspace. */
export function canRestoreWorkspace(workspace: Workspace): boolean {
  return workspace.status === "archived" && workspace.type === "organization" && workspace.role === "owner";
}

const GRANTABLE: readonly WorkspaceRole[] = ["admin", "member", "viewer"];
const ADMIN_MANAGES: readonly WorkspaceRole[] = ["member", "viewer"];

/** Roles the current user may give ``target`` (backend membership/domain/rules.py). */
export function grantableRoles(workspace: Workspace, target: WorkspaceRole): WorkspaceRole[] {
  if (!active(workspace) || target === "owner") return [];
  if (workspace.role === "owner") return [...GRANTABLE];
  if (workspace.role === "admin" && ADMIN_MANAGES.includes(target)) return [...ADMIN_MANAGES];
  return [];
}

export function canRemoveMember(workspace: Workspace, target: WorkspaceRole): boolean {
  if (!active(workspace) || target === "owner") return false;
  return workspace.role === "owner" || (workspace.role === "admin" && ADMIN_MANAGES.includes(target));
}

export function canLeaveWorkspace(workspace: Workspace): boolean {
  return (
    active(workspace) && workspace.type === "organization" && workspace.role !== "owner" && !isGuest(workspace)
  );
}

/** Roles the current user may invite people as (backend can_invite). */
export function invitableRoles(workspace: Workspace): WorkspaceRole[] {
  if (!active(workspace) || workspace.type !== "organization") return [];
  if (workspace.role === "owner") return [...GRANTABLE];
  if (workspace.role === "admin") return [...ADMIN_MANAGES];
  return [];
}

/** Owners and Admins of an organization workspace see the Invitations tab. */
export function canManageInvitations(workspace: Workspace): boolean {
  return workspace.type === "organization" && ADMINS.includes(workspace.role);
}

/**
 * A pending invitation the current user may revoke: one with a role they could
 * invite as, so only the Owner revokes an Admin invitation (backend
 * membership/service/invitations.py).
 */
export function canRevokeInvitation(
  workspace: Workspace,
  invitation: { role: WorkspaceRole; status: string },
): boolean {
  return invitation.status === "pending" && invitableRoles(workspace).includes(invitation.role);
}

/** Owners, Admins and Members create groups. */
export function canCreateGroup(workspace: Workspace): boolean {
  return active(workspace) && workspace.role !== "viewer" && !isGuest(workspace);
}

/** Owners and Admins may read every group (?oversight=true); never for writes. */
export function canOversee(workspace: Workspace): boolean {
  return ADMINS.includes(workspace.role);
}

/** Owners and Admins read the workspace's audit log (backend audit service LOG_ROLES). */
export function canReadAuditLog(workspace: Workspace): boolean {
  return ADMINS.includes(workspace.role);
}

/** Owners and Admins read the workspace's report (backend reporting service). */
export function canReadWorkspaceReport(workspace: Workspace): boolean {
  return ADMINS.includes(workspace.role);
}

/**
 * Only the Owner turns oversight on or off (backend tenancy service), in an
 * active organization workspace: a personal one has nobody else's groups.
 */
export function canSwitchOversight(workspace: Workspace): boolean {
  return active(workspace) && workspace.type === "organization" && workspace.role === "owner";
}

/** Owners, Admins and Members add categories. */
export function canCreateCategory(workspace: Workspace): boolean {
  return active(workspace) && workspace.role !== "viewer" && !isGuest(workspace);
}

/** Only Owners and Admins edit or archive a workspace's own categories. */
export function canManageCategory(workspace: Workspace): boolean {
  return active(workspace) && ADMINS.includes(workspace.role);
}

/** Owners, Admins, Members and a group's guests record expenses; a Viewer only reads. */
export function canRecordExpense(workspace: Workspace): boolean {
  return active(workspace) && workspace.role !== "viewer";
}

/**
 * Edit or reverse an expense: its creator, or an Owner or Admin, while it is
 * active and no money has moved against it (backend expenses service). Never a guest,
 * not even one who added it.
 */
export function canChangeExpense(
  workspace: Workspace,
  expense: Pick<Expense, "status" | "created_by" | "has_completed_settlements">,
  userId: string,
): boolean {
  return (
    canRecordExpense(workspace) &&
    !isGuest(workspace) &&
    expense.status === "active" &&
    !expense.has_completed_settlements &&
    (expense.created_by.id === userId || ADMINS.includes(workspace.role))
  );
}

/** An expense carries at most 10 receipts (API spec 8.4). */
export const MAX_RECEIPTS = 10;

/**
 * Attach a receipt: the expense's creator or someone on it (a payer or in the
 * split), never a Viewer, while the expense is active and has room (backend
 * attachments service). The caller adds the group and oversight checks.
 */
export function canAttachReceipt(
  workspace: Workspace,
  expense: Pick<Expense, "status" | "created_by" | "payers" | "splits" | "attachments">,
  userId: string,
): boolean {
  return (
    canRecordExpense(workspace) &&
    expense.status === "active" &&
    expense.attachments.length < MAX_RECEIPTS &&
    (expense.created_by.id === userId ||
      expense.payers.some((p) => p.user_id === userId) ||
      expense.splits.some((s) => s.user_id === userId))
  );
}

/** A settlement carries at most 3 payment proofs (decisions.md 2026-12-21, item 15). */
export const MAX_PROOFS = 3;

/**
 * Add a payment proof: the payer or the recipient, never a Viewer, while the
 * payment is pending or completed and has room. Proofs are never detached. The
 * caller adds the group and oversight checks.
 */
export function canAddProof(
  workspace: Workspace,
  settlement: { status: string; payer: { id: string }; recipient: { id: string } },
  proofCount: number,
  userId: string,
): boolean {
  return (
    canRecordExpense(workspace) &&
    (settlement.status === "pending" || settlement.status === "completed") &&
    proofCount < MAX_PROOFS &&
    (settlement.payer.id === userId || settlement.recipient.id === userId)
  );
}

/** Take a receipt off: who attached it, an Owner or an Admin, while the expense is active. */
export function canRemoveReceipt(
  workspace: Workspace,
  expense: Pick<Expense, "status">,
  attachment: { attached_by: string },
  userId: string,
): boolean {
  return (
    active(workspace) &&
    expense.status === "active" &&
    (attachment.attached_by === userId || ADMINS.includes(workspace.role))
  );
}

/**
 * Write off a debt: only the workspace Owner, never on a debt they owe
 * themselves, only while it is open or partly paid and no payment on it is
 * waiting for an answer, and never through oversight (backend debts service).
 */
export function canWriteOffDebt(
  workspace: Workspace,
  debt: Pick<Debt, "status" | "debtor"> & { settlements: Pick<DebtSettlement, "status">[] },
  userId: string,
  oversight: boolean,
): boolean {
  return (
    active(workspace) &&
    workspace.role === "owner" &&
    !oversight &&
    debt.debtor.id !== userId &&
    (debt.status === "open" || debt.status === "partially_settled") &&
    !debt.settlements.some((s) => s.status === "pending")
  );
}

/** Only the Owner of an active organization workspace offers ownership (backend transfers service). */
export function canOfferOwnership(workspace: Workspace): boolean {
  return active(workspace) && workspace.type === "organization" && workspace.role === "owner";
}

/**
 * Anyone but the Owner of an organization workspace may be the target of a
 * pending ownership offer; they may decline it in an archived workspace too.
 */
export function mayBeOfferedOwnership(workspace: Workspace): boolean {
  return workspace.type === "organization" && workspace.role !== "owner" && !isGuest(workspace);
}

/** The target accepts only while the workspace is active. */
export function canAcceptOwnership(workspace: Workspace): boolean {
  return active(workspace);
}

/**
 * Invite people from outside the workspace to a group: its managers, in a
 * personal workspace too (backend groups invitations service). Pass whether
 * the user may change the group (useCanManageGroup).
 */
export function canInviteToGroup(workspace: Workspace, managesGroup: boolean): boolean {
  return managesGroup && seesGroupInvitations(workspace);
}

/**
 * A group's managers see its outside invitations, unless they are a Viewer (backend
 * require_manager: a creator demoted to Viewer keeps is_manager but manages nothing).
 */
export function seesGroupInvitations(workspace: Workspace): boolean {
  return workspace.role !== "viewer" && !isGuest(workspace);
}

/**
 * Change a recurring expense's details or schedule: only its creator, because
 * the expenses are added in their name, until it has ended (backend recurring
 * service).
 */
export function canEditRecurring(
  workspace: Workspace,
  item: Pick<RecurringExpense, "status" | "created_by">,
  userId: string,
): boolean {
  return canRecordExpense(workspace) && item.status !== "ended" && item.created_by === userId;
}

/** Pause, resume, skip or delete one: its creator, or an Owner or Admin, until it has ended. */
export function canControlRecurring(
  workspace: Workspace,
  item: Pick<RecurringExpense, "status" | "created_by">,
  userId: string,
): boolean {
  return (
    canRecordExpense(workspace) &&
    item.status !== "ended" &&
    (item.created_by === userId || ADMINS.includes(workspace.role))
  );
}
