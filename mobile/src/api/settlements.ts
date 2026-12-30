/** Recording payments against debts and answering them, as the signed-in user. */

import { session } from "../auth/session";
import type { Money, PersonRef } from "./expenses";
import type { Attachment } from "./files";
import type { Group } from "./groups";
import { segment } from "./http";
import { allPages, type CursorPage } from "./paging";
import type { GroupWorkspace } from "./workspaces";

export type SettlementMethod =
  | "bank_transfer"
  | "jazzcash"
  | "easypaisa"
  | "sadapay"
  | "nayapay"
  | "cash"
  | "other";

export type SettlementStatus = "pending" | "completed" | "rejected" | "cancelled";

export type Settlement = {
  id: string;
  group_id: string;
  debt_id: string;
  expense_id: string;
  payer: PersonRef;
  recipient: PersonRef;
  /** Who recorded it: the payer or the recipient. */
  recorded_by: string;
  amount: Money;
  method: SettlementMethod;
  note: string | null;
  status: SettlementStatus;
  policy_applied: "automatic" | "recipient_confirmation";
  created_at: string;
  completed_at: string | null;
  responded_at: string | null;
  response_note: string | null;
};

/** One step in a payment's life, oldest first. */
export type SettlementChange = {
  from_status: SettlementStatus | null;
  to_status: SettlementStatus;
  actor_id: string;
  note: string | null;
  created_at: string;
};

export type SettlementDetail = Settlement & {
  history: SettlementChange[];
  /** Proofs of payment, oldest first. Only the detail call carries them. */
  attachments: Attachment[];
};

/** The API's limit on one payment's proofs. A proof is never detached. */
export const MAX_PROOFS = 3;

/**
 * Who may add a proof: the payer or the recipient of a pending or completed
 * payment, who may write (not a Viewer) in an active workspace and group,
 * while there is room for one more. A group that couldn't be read (`null`) is
 * left to the server, as the rest of the payment screen does.
 */
export function canAttachProof(
  payment: Pick<SettlementDetail, "status" | "payer" | "recipient" | "attachments">,
  me: string | null,
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Pick<Group, "status"> | null,
): boolean {
  if (me === null) return false;
  if (workspace.status !== "active" || workspace.role === "viewer") return false;
  if (group !== null && group.status !== "active") return false;
  if (payment.status !== "pending" && payment.status !== "completed") return false;
  if (payment.attachments.length >= MAX_PROOFS) return false;
  return payment.payer.id === me || payment.recipient.id === me;
}

export type NewSettlement = {
  debt_id: string;
  amount: Money;
  method: SettlementMethod;
  note: string | null;
};

/** One payment between two people over several debts, all owed the same way round. */
export type NewTogether = {
  items: { debt_id: string; amount: Money }[];
  method: SettlementMethod;
  note: string | null;
};

export type SettlementFilters = {
  role?: "payer" | "recipient";
  status?: SettlementStatus;
  group_id?: string;
  debt_id?: string;
};

/** The API's limit on a payment's note, and on a rejection's, in characters. */
export const NOTE_MAX = 500;
/** One page of a group's payments. */
export const SETTLEMENT_PAGE_LIMIT = 50;

/** The methods in the order they are offered. */
export const METHODS: readonly SettlementMethod[] = [
  "bank_transfer",
  "jazzcash",
  "easypaisa",
  "sadapay",
  "nayapay",
  "cash",
  "other",
];

export const METHOD_LABELS: Record<SettlementMethod, string> = {
  bank_transfer: "Bank transfer",
  jazzcash: "JazzCash",
  easypaisa: "Easypaisa",
  sadapay: "SadaPay",
  nayapay: "NayaPay",
  cash: "Cash",
  other: "Other",
};

export const STATUS_LABELS: Record<SettlementStatus, string> = {
  pending: "Waiting for confirmation",
  completed: "Completed",
  rejected: "Rejected",
  cancelled: "Cancelled",
};

const settlementsOf = (workspaceId: string) => `/workspaces/${segment(workspaceId)}/settlements`;
const settlementPath = (workspaceId: string, settlementId: string) =>
  `${settlementsOf(workspaceId)}/${segment(settlementId)}`;

/**
 * Record a payment against one debt. The key makes a retry of the same
 * payment apply once: send the same key only with the same body.
 */
export function recordSettlement(
  workspaceId: string,
  body: NewSettlement,
  idempotencyKey: string,
): Promise<Settlement> {
  return session.authorized<Settlement>(settlementsOf(workspaceId), {
    method: "POST",
    body,
    idempotencyKey,
  });
}

/** Record one payment over several debts, all or nothing; the key works as above. */
export async function recordTogether(
  workspaceId: string,
  body: NewTogether,
  idempotencyKey: string,
): Promise<Settlement[]> {
  const { data } = await session.authorized<{ data: Settlement[] }>(
    `${settlementsOf(workspaceId)}/batch`,
    { method: "POST", body, idempotencyKey },
  );
  return data;
}

/** Answer payments made together, all or none of them. One alone goes to its own endpoint. */
export async function answerSettlements(
  workspaceId: string,
  settlementIds: string[],
  answer: "confirm" | "reject" | "cancel",
  note: string | null = null,
): Promise<void> {
  if (settlementIds.length === 1) {
    const [id] = settlementIds;
    if (answer === "confirm") await confirmSettlement(workspaceId, id);
    else if (answer === "reject") await rejectSettlement(workspaceId, id, note);
    else await cancelSettlement(workspaceId, id);
    return;
  }
  await session.authorized(`${settlementsOf(workspaceId)}/batch/${answer}`, {
    method: "POST",
    body: { settlement_ids: settlementIds, ...(note ? { note } : {}) },
  });
}

/** Every payment the signed-in person can see that matches the filters, newest first. */
export function listSettlements(
  workspaceId: string,
  signal?: AbortSignal,
  filters: SettlementFilters = {},
): Promise<Settlement[]> {
  return allPages<Settlement>(settlementsOf(workspaceId), signal, filters);
}

/** The newest page of payments matching the filters. */
export function listSettlementsPage(
  workspaceId: string,
  filters: SettlementFilters,
  signal?: AbortSignal,
  limit = SETTLEMENT_PAGE_LIMIT,
): Promise<CursorPage<Settlement>> {
  const query: Record<string, string | number> = { limit };
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined) query[key] = value;
  }
  return session.authorized<CursorPage<Settlement>>(settlementsOf(workspaceId), { query, signal });
}

/** One payment with its status history. */
export function getSettlement(
  workspaceId: string,
  settlementId: string,
  signal?: AbortSignal,
): Promise<SettlementDetail> {
  return session.authorized<SettlementDetail>(settlementPath(workspaceId, settlementId), {
    signal,
  });
}

/** The recipient says the money arrived. */
export function confirmSettlement(workspaceId: string, settlementId: string): Promise<Settlement> {
  return session.authorized<Settlement>(`${settlementPath(workspaceId, settlementId)}/confirm`, {
    method: "POST",
  });
}

/** The recipient says the money didn't arrive, with an optional note. */
export function rejectSettlement(
  workspaceId: string,
  settlementId: string,
  note: string | null,
): Promise<Settlement> {
  return session.authorized<Settlement>(`${settlementPath(workspaceId, settlementId)}/reject`, {
    method: "POST",
    body: note ? { note } : {},
  });
}

/** Whoever recorded a pending payment withdraws it. */
export function cancelSettlement(workspaceId: string, settlementId: string): Promise<Settlement> {
  return session.authorized<Settlement>(`${settlementPath(workspaceId, settlementId)}/cancel`, {
    method: "POST",
  });
}
