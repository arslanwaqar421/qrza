/**
 * Errors the API client raises. Screens branch on `code` (the API's stable
 * Problem Details code), never on `title` or `detail`, which are for people.
 */

export type FieldError = { pointer: string; message: string };

/** What a 409 `account_deletion_requested` carries: how to cancel, and until when. */
export type Cancellation = { ticket: string; deletionAt: string | null };

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fieldErrors: FieldError[];
  readonly requestId: string | null;
  /**
   * The single-use ticket on a 409 `account_deactivated`. Held only in memory:
   * never logged or stored.
   */
  readonly reactivationTicket: string | null;
  /** The same for a 409 `account_deletion_requested`: a single-use ticket, only in memory. */
  readonly cancellation: Cancellation | null;

  constructor(
    status: number,
    code: string,
    detail: string | null,
    fieldErrors: FieldError[] = [],
    requestId: string | null = null,
    reactivationTicket: string | null = null,
    cancellation: Cancellation | null = null,
  ) {
    super(detail ?? code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fieldErrors = fieldErrors;
    this.requestId = requestId;
    this.reactivationTicket = reactivationTicket;
    this.cancellation = cancellation;
  }
}

/** The request never got an answer: offline, DNS, TLS or a timeout. */
export class NetworkError extends Error {
  constructor(message = "network_unavailable") {
    super(message);
    this.name = "NetworkError";
  }
}

/** The caller cancelled the request (for example, the screen went away). Screens ignore it. */
export class AbortedError extends Error {
  constructor() {
    super("aborted");
    this.name = "AbortedError";
  }
}

/** The session ended (signed out, or the refresh token was refused). */
export class SignedOutError extends Error {
  constructor() {
    super("signed_out");
    this.name = "SignedOutError";
  }
}

/**
 * A list was longer than the app reads in one go. It is refused rather than
 * shown cut short, because a partial list (of debts, say) would mislead.
 */
export class TooManyItemsError extends Error {
  readonly code = "too_many_items";

  constructor() {
    super("too_many_items");
    this.name = "TooManyItemsError";
  }
}

// A Map, so a code such as "constructor" can never match an inherited property.
const MESSAGES = new Map<string, string>(
  Object.entries({
    invalid_credentials: "The email or password is incorrect.",
    email_unavailable: "This email can't be used to create an account.",
    rate_limited: "Too many attempts. Wait a minute and try again.",
    service_unavailable: "QRZA is busy right now. Try again shortly.",
    validation_failed: "Some details aren't right. Check the form and try again.",
    not_found: "We couldn't find that. It may have been removed, or you no longer have access.",
    forbidden: "You don't have permission to do that.",
    conflict: "That changed while you were working. Refresh and try again.",
    workspace_archived: "This workspace is archived, so it can't be changed.",
    currency_locked: "The currency can't change once the workspace has expenses.",
    personal_workspace: "Your personal workspace can't be archived or shared.",
    owner_cannot_leave: "The Owner can't leave or be removed from the workspace.",
    open_balances: "Open balances have to be settled or written off first.",
    group_archived: "This group is archived, so it can't be changed.",
    already_participant: "This person is already in the group.",
    not_workspace_member: "Only members of this workspace can be added to a group.",
    remove_self: "To take yourself out of a group, leave it instead.",
    last_manager: "The group needs another manager before its last manager leaves.",
    transfer_not_found:
      "We couldn't find that ownership offer. It may have been withdrawn, or you no longer have access.",
    transfer_already_pending: "An ownership offer is already waiting for an answer.",
    transfer_not_pending: "This ownership offer has already been answered, cancelled or expired.",
    invalid_transfer_target: "Ownership can only go to another active member of this workspace.",
    personal_workspace_restricted: "Your personal workspace can't change owner.",
    invitation_not_pending: "Only a pending invitation can be revoked.",
    invitation_already_pending:
      "They've already been invited to this group and haven't answered yet.",
    invitation_invalid: "This invitation code isn't valid. Ask for a new one.",
    email_unverified:
      "This invitation couldn't be accepted. Email invitations need a verified email address.",
    expense_not_found:
      "We couldn't find that expense. It may have been removed, or you no longer have access.",
    version_conflict:
      "Someone changed this expense. It has been reloaded, so check it and try again.",
    precondition_required: "This expense needs reloading before it can change. Try again.",
    settlements_exist:
      "Money has already been settled against this expense, so it can't be changed.",
    expense_reversed: "This expense has been reversed, so it can't be changed.",
    invalid_expense: "Some details of this expense aren't right. Check them and try again.",
    invalid_money: "An amount isn't right. Check the amounts and try again.",
    debt_not_found:
      "We couldn't find that debt. It may have been removed, or you no longer have access.",
    debt_not_open: "This debt is already settled or closed.",
    pending_settlements_exist:
      "A payment on this debt is waiting for an answer. It has to be confirmed, rejected or cancelled first.",
    settlement_not_found:
      "We couldn't find that payment. It may have been removed, or you no longer have access.",
    settlement_not_pending: "This payment has already been answered or cancelled.",
    settlement_exceeds_outstanding:
      "That's more than is still owed on this debt, counting payments waiting to be confirmed.",
    not_settlement_recipient:
      "Only the person receiving the money can confirm or reject this payment.",
    not_settlement_payer: "Only the person who recorded this payment can cancel it.",
    invalid_settlement: "Some details of this payment aren't right. Check them and try again.",
    idempotency_key_reused:
      "A payment from this screen was already saved. Check Settle up before recording another.",
    account_deactivated: "This account is deactivated.",
    account_deletion_requested: "This account is going to be deleted.",
    member_has_open_balances:
      "Settle all your balances and pending payments first, in every workspace.",
    last_owner: "You still own a workspace. Hand it over to someone else or archive it first.",
    user_deactivated: "Someone here has a deactivated account, so they can't be added.",
    token_invalid: "This link is invalid or has expired. Ask for a new one.",
    email_not_verified: "Verify your email address first, then answer the invitation.",
    invitation_email_mismatch:
      "This invitation was sent to another email address. Sign in with that address to answer it.",
    already_workspace_member:
      "You're already a member of this workspace. Ask a group manager to add you to the group.",
    invalid_current_password: "The current password is incorrect.",
    account_exists_link_required:
      "An account with this email already exists. Sign in with your password, then link Google from the Account screen.",
    oauth_failed: "Signing in with Google didn't work. Try again.",
    reveal_rate_limited:
      "You've seen too many full account numbers in the last hour. Try again later.",
    reauthentication_required: "Confirm your password to continue.",
    identity_already_linked: "That Google account is already linked to another QRZA account.",
    provider_already_linked: "A Google account is already linked to your account.",
    identity_not_found: "No Google account is linked to your account.",
    last_sign_in_method:
      "Google is your only way to sign in. Use \"Forgot your password?\" on the sign-in screen to set a password first.",
    invalid_provider: "Choose a bank or wallet from the list.",
    invalid_iban: "Enter a valid Pakistani IBAN for the chosen bank (PK and 22 more characters).",
    invalid_account_number: "Enter a valid account number for the chosen bank or wallet.",
    duplicate_payment_account: "You've already added this account.",
    payment_account_limit: "You can keep up to 10 active payment accounts. Deactivate one first.",
    payment_account_deactivated: "This payment account is deactivated, so it can't be changed.",
    payment_account_not_found:
      "We couldn't find that payment account. It may have been removed.",
    payment_account_unavailable: "This payment account can't be shown right now. Try again later.",
    invalid_schedule: "These dates can't be used. Check them and try again.",
    recurring_limit:
      "This group has as many recurring expenses as it can. Delete one first.",
    recurring_creator_limit:
      "You have as many recurring expenses in this group as you can. Delete one first.",
    recurring_workspace_limit:
      "This workspace has as many recurring expenses as it can. Delete one first.",
    recurring_workspace_creator_limit:
      "You have as many recurring expenses in this workspace as you can. Delete one first.",
    recurring_not_found:
      "We couldn't find that recurring expense. It may have been removed, or you no longer have access.",
    recurring_ended: "This recurring expense has already ended.",
    recurring_not_active: "This recurring expense isn't active, so it can't be paused.",
    recurring_not_paused: "This recurring expense isn't paused, so it can't be resumed.",
    invalid_skip: "That date can't be skipped. It may already be added or skipped.",
    too_many_skips: "Too many dates are skipped already.",
    // Not an API code: the add-expense screen's name for a schedule whose reply was lost.
    recurring_maybe_saved:
      "Can't reach QRZA, but it may have been saved. Check the group's recurring expenses before trying again.",
    comment_not_found:
      "We couldn't find that comment. It may have been removed, or you no longer have access.",
    comment_deleted: "This comment was already deleted.",
    invalid_parent: "You can only reply to a comment that is still there, not to another reply.",
    // Reports and the audit log both use this code; reports also cap the period at 366 days.
    invalid_period:
      "Those dates don't work. The To date must be on or after the From date, and a report covers at most 366 days.",
    report_timeout: "The report took too long. Try a shorter period.",
    file_too_large: "That image is over 10 MB. Choose a smaller one.",
    file_type_not_allowed: "Only JPEG, PNG or WEBP images can be added.",
    storage_quota_exceeded:
      "This workspace has used all its file storage, so no more images can be added.",
    too_many_pending_uploads:
      "Too many uploads are still in progress. Wait a few minutes and try again.",
    upload_expired: "The upload took too long. Add the image again.",
    // Not an API code: storage refused the presigned POST.
    upload_failed: "The image couldn't be uploaded. Try again.",
    file_not_found: "We couldn't find that file. It may have been removed.",
    file_not_ready: "The image is still being checked. Try again in a moment.",
    attachment_limit_reached: "No more images can be added here.",
    settlement_closed: "This payment was cancelled or rejected, so no proof can be added.",
    attachment_not_found: "That receipt was already removed.",
    invalid_file_purpose: "That image was uploaded for something else. Add it again.",
    // Not an API code: the add-expense screen's name for idempotency_key_reused.
    expense_already_saved:
      "An expense from this screen was already saved. Check the group's expenses before adding another.",
  }),
);

/**
 * Words to show a person for any error. Server `detail` text is not shown,
 * because a screen should not echo whatever an unexpected response carried.
 */
export function messageFor(error: unknown): string {
  if (error instanceof NetworkError) {
    return "Can't reach QRZA. Check your connection and try again.";
  }
  if (error instanceof AbortedError) {
    return "Cancelled.";
  }
  if (error instanceof SignedOutError) {
    return "Your session ended. Sign in again.";
  }
  if (error instanceof TooManyItemsError) {
    return "This list is too long for the app to show in full, so it isn't shown.";
  }
  if (error instanceof ApiError) {
    return MESSAGES.get(error.code) ?? "Something went wrong. Try again.";
  }
  return "Something went wrong. Try again.";
}

/**
 * Which fields the API refused, by the last part of their JSON pointer, e.g.
 * "email". Only the names are given: the server's wording is never shown.
 */
export function failedFields(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  const out = new Set<string>();
  for (const item of error.fieldErrors) {
    const key = item.pointer.split("/").filter(Boolean).pop();
    if (key) out.add(key);
  }
  return [...out];
}
