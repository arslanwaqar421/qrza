/** Response bodies of the QRZA API (API Specification), as the admin uses them. */

export type WorkspaceRole = "owner" | "admin" | "member" | "viewer";
export type SettlementPolicy = "automatic" | "recipient_confirmation";

/** "external" is a guest: someone in a group who is no member of its workspace. */
export type WorkspaceAccess = WorkspaceRole | "external";

export interface Workspace {
  id: string;
  type: "personal" | "organization";
  name: string;
  description: string | null;
  /** The logo to show (GET /pictures/{id}), null for none. */
  logo_id?: string | null;
  base_currency: string;
  settlement_policy: SettlementPolicy;
  /** Owner's switch: Owners and Admins may read, audited, groups they are not in. */
  oversight_enabled: boolean;
  status: "active" | "archived";
  archived_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  role: WorkspaceAccess;
  /** True once the workspace has an expense: base_currency can no longer change. */
  currency_locked: boolean;
}

/** A cursor-paged list (API spec 1.3): pass `next_cursor` back as `cursor` for the next page. */
export interface CursorPage<T> {
  data: T[];
  next_cursor: string | null;
}

export interface Member {
  id: string;
  display_name: string;
  /** The profile picture to show (GET /pictures/{id}), null for none. */
  avatar_id?: string | null;
  role: WorkspaceRole;
  status: "active" | "left" | "removed";
  joined_at: string;
}

/** One person in the workspace's people picker (GET {ws}/directory): active members only. */
export interface DirectoryEntry {
  id: string;
  display_name: string;
  avatar_id?: string | null;
  role: WorkspaceRole;
}

export type GrantableRole = Exclude<WorkspaceRole, "owner">;

export interface Invitation {
  id: string;
  kind: "email" | "link";
  email: string | null;
  role: GrantableRole;
  max_uses: number | null;
  use_count: number;
  status: "pending" | "accepted" | "rejected" | "revoked" | "expired" | "exhausted";
  expires_at: string;
  created_by: string;
  created_at: string;
}

export interface CreatedInvitation extends Invitation {
  /** Shown once, when the invitation is created. Never stored. */
  token: string;
}

/** What a workspace invitation's holder sees before joining (POST /invitations/preview). */
export interface InvitationPreview {
  workspace_name: string;
  inviter_name: string;
  role: GrantableRole;
  kind: "email" | "link";
  expires_at: string;
}

export interface TransferPerson {
  id: string;
  /** Null once the person is no longer an active member. */
  display_name: string | null;
}

/** A workspace ownership transfer (backend membership TransferResponse). */
export interface OwnershipTransfer {
  id: string;
  workspace_id: string;
  from_user: TransferPerson;
  to_user: TransferPerson;
  status: "pending" | "accepted" | "declined" | "cancelled" | "expired";
  expires_at: string;
  created_at: string;
  responded_at: string | null;
}

/** The pending offer, for the Owner and its target; null for everyone else. */
export interface PendingTransfer {
  transfer: OwnershipTransfer | null;
}

/** An invitation to one group for someone outside the workspace. Never carries its token. */
export interface GroupInvitation {
  id: string;
  email: string;
  status: "pending" | "accepted" | "rejected" | "revoked" | "expired";
  expires_at: string;
}

export interface Group {
  id: string;
  name: string;
  description: string | null;
  /** The picture to show (GET /pictures/{id}), null for none. */
  image_id?: string | null;
  status: "active" | "archived";
  created_by: string;
  archived_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  /** True when the current user may rename, archive and change participants. */
  is_manager: boolean;
}

/** A group the current user is a guest of (GET /me/shared-groups). */
export interface SharedGroup {
  workspace_id: string;
  workspace_name: string;
  workspace_status: "active" | "archived";
  currency: string;
  settlement_policy: SettlementPolicy;
  group_id: string;
  group_name: string;
  group_status: "active" | "archived";
  shared_by: string;
  joined_at: string;
  /** Signed decimal: positive when the current user is owed, negative when they owe. */
  net: string;
}

export interface Participant {
  user_id: string;
  display_name: string;
  avatar_id?: string | null;
  role: "manager" | "member" | "viewer" | "external";
  status: "active" | "left" | "removed";
  joined_at: string;
}

export interface Balance {
  user_id: string;
  display_name: string | null;
  /** Signed decimal: positive when the person is owed, negative when they owe. */
  net: string;
}

export interface GroupBalances {
  currency: string;
  items: Balance[];
}

export interface Category {
  id: string;
  name: string;
  icon: string;
  color: string;
  system: boolean;
  /** The ETag a change is based on (If-Match). */
  version: number;
  status: "active" | "archived";
}

export type SplitMethod = "equal" | "exact" | "percentage" | "shares";

export interface Money {
  /** Decimal text with the currency's decimals, e.g. "6000.00". */
  amount: string;
  currency: string;
}

export interface Person {
  id: string;
  display_name: string | null;
  /** Only where the API sends it: debts and my balances. */
  avatar_id?: string | null;
}

export interface ExpenseSummary {
  id: string;
  group_id: string;
  status: "active" | "reversed";
  title: string;
  amount: Money;
  category: { id: string; name: string | null };
  expense_date: string;
  split_method: SplitMethod;
  /** The expense's ETag is this number in quotes; edits and reversals send it as If-Match. */
  revision_no: number;
  version: number;
  created_by: Person;
  my_share: string;
  /** What the current user paid minus their share; negative when they owe. */
  my_net: string;
  created_at: string;
  updated_at: string;
}

export interface ExpensePayer {
  user_id: string;
  amount: string;
}

export interface ExpenseSplit {
  user_id: string;
  share: string;
  amount: string | null;
  percent: string | null;
  shares: string | null;
}

export interface ExpenseDebt {
  id: string;
  debtor_id: string;
  creditor_id: string;
  original: string;
  outstanding: string;
  status: string;
}

/** A file attached to an expense or settlement; its bytes come from /api/files. */
export interface Attachment {
  file_id: string;
  content_type: string;
  size_bytes: number;
  attached_by: string;
  attached_at: string;
}

export interface Expense extends ExpenseSummary {
  description: string | null;
  payers: ExpensePayer[];
  splits: ExpenseSplit[];
  debts: ExpenseDebt[];
  has_completed_settlements: boolean;
  attachments: Attachment[];
}

export interface ExpenseRevision {
  revision_no: number;
  kind: "original" | "edit" | "correction" | "reversal";
  title: string;
  description: string | null;
  amount: Money;
  category_id: string;
  expense_date: string;
  split_method: SplitMethod;
  reason: string | null;
  created_by: Person;
  created_at: string;
  payers: ExpensePayer[];
  splits: ExpenseSplit[];
}

export type SettlementMethod = "bank_transfer" | "jazzcash" | "easypaisa" | "sadapay" | "nayapay" | "cash" | "other";
export type SettlementStatus = "pending" | "completed" | "rejected" | "cancelled";

export interface Settlement {
  id: string;
  group_id: string;
  debt_id: string;
  expense_id: string;
  payer: Person;
  recipient: Person;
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
}

/** One settlement as ``GET /settlements/{id}`` returns it: with its payment proofs. */
export interface SettlementDetail extends Settlement {
  attachments: Attachment[];
}

export type DebtStatus = "open" | "partially_settled" | "settled" | "superseded" | "written_off";

/** One debt between two people from an expense (API spec 9.1). */
export interface Debt {
  id: string;
  group_id: string;
  expense_id: string;
  expense_title: string | null;
  debtor: Person;
  creditor: Person;
  original: Money;
  current: Money;
  outstanding: Money;
  status: DebtStatus;
  created_at: string;
  settled_at: string | null;
}

export interface LedgerEntry {
  entry_type: "origination" | "settlement" | "supersede" | "write_off";
  /** Signed decimal: "-50.00" pays the debt down. */
  amount: string;
  outstanding_after: string;
  settlement_id: string | null;
  actor_id: string;
  created_at: string;
}

export interface DebtSettlement {
  id: string;
  amount: string;
  method: string;
  status: string;
  created_at: string;
}

export interface DebtDetail extends Debt {
  entries: LedgerEntry[];
  settlements: DebtSettlement[];
}

export interface MyBalances {
  currency: string;
  owed_to_me: string;
  i_owe: string;
  /** Signed: positive when others owe the current user more than they owe. */
  net: string;
  /** Signed per person: positive when they owe the current user. */
  people: { person: Person; net: string }[];
}

/** The home screen's totals for the current user (GET {ws}/dashboard). */
export interface Dashboard {
  currency: string;
  /** Open now, netted per person; ``net`` is signed like MyBalances.net. */
  outstanding: { owed_to_me: string; i_owe: string; net: string };
  /** Payments to the current user waiting for their confirmation. */
  pending_to_confirm: number;
  /** The current user's payments waiting for the recipient. */
  pending_awaiting: number;
  /** Newest first, from the groups the current user takes part in. */
  recent_activity: ActivityItem[];
}

/** Who did something; null display name once the caller can no longer see them. */
export interface Actor {
  id: string;
  display_name: string | null;
}

/** One entry of a group's activity timeline (API spec 11.2). */
export interface ActivityItem {
  id: string;
  /** Null for something the system did. */
  actor: Actor | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  summary: string;
  created_at: string;
}

/** One audit log event; sensitive values in before/after were masked by the API. */
export interface AuditEvent extends ActivityItem {
  group_id: string | null;
  actor_type: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
}

export type ProviderKind = "bank" | "wallet";

/** A bank or wallet a payment account can be at (GET /payment-providers). */
export interface PaymentProvider {
  id: string;
  code: string;
  name: string;
  kind: ProviderKind;
  logo_key: string | null;
  account_number_pattern: string;
  iban_supported: boolean;
}

/** A payment account, masked to its last four digits. */
export interface PaymentAccount {
  id: string;
  user_id: string;
  provider: { id: string; code: string; name: string; kind: ProviderKind };
  account_type: "bank_account" | "mobile_wallet";
  account_title: string;
  masked_number: string;
  last4: string;
  has_iban: boolean;
  nickname: string | null;
  is_default: boolean;
  status: "active" | "deactivated";
  version: number;
  created_at: string;
  updated_at: string;
}

/** A reveal answer: the full number. Kept only in the state of the screen showing it. */
export interface RevealedAccount {
  id: string;
  account_number: string;
  iban: string | null;
}

export type RecurringRule = "once" | "daily" | "weekly" | "monthly" | "yearly";
export type RecurringStatus = "active" | "paused" | "ended";

/** The create-expense body without its date, as a recurring expense keeps it (API spec 11.4). */
export interface RecurringTemplate {
  title: string;
  description: string | null;
  category_id: string;
  amount: Money;
  payers: ExpensePayer[];
  split: {
    method: SplitMethod;
    participants: { user_id: string; amount?: string | null; percent?: string | null; shares?: string | null }[];
  };
}

/** A recurring or scheduled one-off expense. Its ETag is ``version`` in quotes. */
export interface RecurringExpense {
  id: string;
  group_id: string;
  created_by: string;
  template: RecurringTemplate;
  rule: RecurringRule;
  interval: number;
  /** Plain dates (YYYY-MM-DD). */
  start_date: string;
  end_date: string | null;
  next_occurrence: string | null;
  status: RecurringStatus;
  skipped_dates: string[];
  failure_count: number;
  last_error_code: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

/** A comment on an expense; a deleted one has no author or body. */
export interface Comment {
  id: string;
  expense_id: string;
  parent_id: string | null;
  author: CommentAuthor | null;
  body: string | null;
  deleted: boolean;
  created_at: string;
  edited_at: string | null;
}

export interface CommentAuthor {
  id: string;
  display_name: string | null;
  avatar_id?: string | null;
}

/** Report amounts are decimal text in ``currency``; a net is signed (API spec 11.3). */
export interface PaidShare {
  paid: string;
  share: string;
  net: string;
}

export interface Spent {
  expense_count: number;
  amount: string;
}

export interface CategoryRef {
  id: string;
  name: string | null;
}

/** The period the answer covers, both dates included (YYYY-MM-DD). */
interface Report {
  from: string;
  to: string;
  currency: string;
}

/** GET {ws}/reports/personal */
export interface PersonalReport extends Report {
  totals: PaidShare;
  by_month: (PaidShare & { month: string })[];
  by_category: (PaidShare & { category: CategoryRef })[];
  /** Payments completed in the period. */
  settled: { paid: string; received: string };
  /** Open now, netted per person. */
  outstanding: { owed_to_me: string; i_owe: string; net: string };
}

interface SpendingReport extends Report {
  totals: Spent;
  by_month: (Spent & { month: string })[];
  by_category: (Spent & { category: CategoryRef })[];
}

/** GET {ws}/reports/groups/{group_id} */
export interface GroupReport extends SpendingReport {
  group_id: string;
  people: (PaidShare & { person: { id: string; display_name: string | null } })[];
}

/** GET {ws}/reports/workspace */
export interface WorkspaceReport extends SpendingReport {
  /** Open now on the debts of the groups in the report. */
  open_balances: string;
}

export type ExportScope = "personal" | "group" | "workspace";
export type ExportFormat = "csv" | "pdf";

/** GET {ws}/exports/{export_id} */
export interface ReportExport {
  id: string;
  format: ExportFormat;
  status: "queued" | "running" | "ready" | "failed" | "expired";
  error_code: string | null;
  /** Only while ready; a new 5-minute link on every read. */
  download_url: string | null;
}
