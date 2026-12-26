/** A list with more pages than ``allPages`` reads, rather than a list cut short. */
export class TooManyItemsError extends Error {
  constructor() {
    super("too_many_items");
    this.name = "TooManyItemsError";
  }
}

/** A problem answer from the API (RFC 9457), as the admin UI sees it. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly detail?: string,
    readonly fieldErrors: { pointer: string; message: string }[] = [],
  ) {
    super(detail ?? code);
    this.name = "ApiError";
  }
}

/** Accounts that can be brought back at sign-in. */
export type Restorable = "deactivated" | "deletion_requested";

/** What the sign-in page offers someone who left QRZA. */
export interface RestoreOffer {
  kind: Restorable;
  /** Null after a Google sign-in: the admin server keeps it in a cookie. */
  ticket: string | null;
  /** When a requested deletion takes effect. */
  deletionAt: string | null;
}

/** The right password for an account that is deactivated or waiting to be deleted. */
export class AccountClosedError extends ApiError {
  constructor(
    status: number,
    code: string,
    readonly offer: RestoreOffer,
  ) {
    super(status, code);
    this.name = "AccountClosedError";
  }
}

export const CSRF_HEADERS = { "X-QRZA-CSRF": "1" };

/** Called when the session is gone; the app shell sends the user to sign in. */
let onSignedOut: () => void = () => {};

export function setSignedOutHandler(handler: () => void): void {
  onSignedOut = handler;
}

/** Tell the app shell the session is gone (for calls that do not go through ``api``). */
export function notifySignedOut(): void {
  onSignedOut();
}

export async function toError(response: Response): Promise<ApiError> {
  let body: Record<string, unknown> = {};
  try {
    body = await response.json();
  } catch {
    // Not JSON: fall back to the status alone.
  }
  const code = typeof body.code === "string" ? body.code : `http_${response.status}`;
  const detail = typeof body.detail === "string" ? body.detail : undefined;
  const fieldErrors = Array.isArray(body.errors)
    ? body.errors.filter(
        (e): e is { pointer: string; message: string } =>
          typeof e?.pointer === "string" && typeof e?.message === "string",
      )
    : [];
  const deletionAt = typeof body.deletion_at === "string" ? body.deletion_at : null;
  if (code === "account_deactivated" && typeof body.reactivation_ticket === "string") {
    const offer = { kind: "deactivated", ticket: body.reactivation_ticket, deletionAt: null } as const;
    return new AccountClosedError(response.status, code, offer);
  }
  if (code === "account_deletion_requested" && typeof body.cancellation_ticket === "string") {
    const offer = { kind: "deletion_requested", ticket: body.cancellation_ticket, deletionAt } as const;
    return new AccountClosedError(response.status, code, offer);
  }
  return new ApiError(response.status, code, detail, fieldErrors);
}

interface SendOptions {
  body?: unknown;
  ifMatch?: string;
  idempotencyKey?: string;
}

async function send(url: string, method: string, { body, ifMatch, idempotencyKey }: SendOptions = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json", ...CSRF_HEADERS };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (ifMatch !== undefined) headers["If-Match"] = ifMatch;
  if (idempotencyKey !== undefined) headers["Idempotency-Key"] = idempotencyKey;
  return fetch(url, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
    cache: "no-store",
  });
}

/**
 * Call the QRZA API through the admin server. ``path`` is the API path under
 * /api/v1, e.g. "/workspaces". ``ifMatch`` is the ETag a change was based on;
 * ``idempotencyKey`` lets a retried write replay instead of happening twice.
 * Throws ApiError for any non-2xx answer.
 */
export async function api<T>(
  path: string,
  init: { method?: string } & SendOptions = {},
): Promise<T> {
  const { method = "GET", ...options } = init;
  const response = await send(`/api/bff${path}`, method, options);
  if (response.status === 401) {
    onSignedOut();
    throw await toError(response);
  }
  if (!response.ok) throw await toError(response);
  // A 204 never has a body, and a 202 may not.
  const text = await response.text();
  return (text === "" ? undefined : JSON.parse(text)) as T;
}

export interface Account {
  id: string;
  email: string | null;
  display_name: string;
  email_verified_at: string | null;
  last_active_workspace_id: string | null;
  /** Only on the full profile (GET /me); sign-in answers leave them out. */
  phone_e164?: string | null;
  locale?: Locale;
  avatar_id?: string | null;
}

export type Locale = "en" | "ur";

/** The signed-in user's full profile (GET and PATCH /me). */
export interface Profile extends Account {
  phone_e164: string | null;
  locale: Locale;
  onboarding_completed_at: string | null;
  created_at: string;
  updated_at: string;
}

/** The signed-in user, or null when there is no session. */
export async function currentUser(): Promise<Account | null> {
  const response = await send("/api/session", "GET");
  if (response.status === 401) return null;
  if (!response.ok) throw await toError(response);
  return (await response.json()) as Account;
}

export async function signIn(email: string, password: string): Promise<Account> {
  const response = await send("/api/session/login", "POST", { body: { email, password } });
  if (!response.ok) throw await toError(response);
  return ((await response.json()) as { user: Account }).user;
}

/** What a Google sign-in left to bring back, or null. */
export async function pendingRestore(): Promise<RestoreOffer | null> {
  const response = await send("/api/session/restore", "GET");
  if (response.status === 404) return null;
  if (!response.ok) throw await toError(response);
  const { kind, deletion_at } = (await response.json()) as { kind: Restorable; deletion_at: string | null };
  return { kind, ticket: null, deletionAt: deletion_at };
}

/** Bring the account back and sign in. Throws ApiError (token_invalid once the offer has expired). */
export async function restoreAccount({ kind, ticket }: RestoreOffer): Promise<void> {
  const response = await send("/api/session/restore", "POST", ticket === null ? {} : { body: { kind, ticket } });
  if (!response.ok) throw await toError(response);
}

/** Forget an offer the user turned down. */
export async function declineRestore({ ticket }: RestoreOffer): Promise<void> {
  if (ticket === null) await send("/api/session/restore", "DELETE");
}

/** A sign-in method of the signed-in user (GET /api/session/identities). */
export interface Identity {
  provider: string;
  provider_email: string | null;
  linked_at: string;
}

export interface SignInMethods {
  items: Identity[];
  has_password: boolean;
  /** Whether this admin offers Google at all (QRZA_ADMIN_GOOGLE_SIGN_IN). */
  google_available: boolean;
}

/**
 * Call one of the admin server's own /api/session routes as the signed-in
 * user. Throws ApiError for any non-2xx answer; a 401 tells the app shell the
 * session is gone.
 */
export async function sessionCall<T>(path: string, method = "GET"): Promise<T> {
  const response = await send(`/api/session${path}`, method);
  if (response.status === 401) {
    onSignedOut();
    throw await toError(response);
  }
  if (!response.ok) throw await toError(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Why Google can't be unlinked while it is the only way to sign in. */
export const LAST_SIGN_IN_METHOD =
  'Google is your only way to sign in. Use "Forgot password" on the sign-in page to set a password, then unlink Google.';

/** Finish a Google sign-in the admin server has waiting. Throws ApiError (oauth_failed, ...). */
export async function finishGoogleSignIn(): Promise<void> {
  const response = await send("/api/session/google/finish", "POST");
  if (!response.ok) throw await toError(response);
}

/** Sign out. Throws ApiError when the admin server did not end the session. */
export async function signOut(): Promise<void> {
  const response = await send("/api/session/logout", "POST");
  if (!response.ok) throw await toError(response);
}

/** Create an account and sign in (the API mails a verification link). */
export async function signUp(email: string, password: string, displayName: string): Promise<Account> {
  const response = await send("/api/session/register", "POST", {
    body: { email, password, display_name: displayName },
  });
  if (!response.ok) throw await toError(response);
  return ((await response.json()) as { user: Account }).user;
}

/** Mail the signed-in user a new verification link. */
export async function resendVerification(): Promise<void> {
  const response = await send("/api/session/resend-verification", "POST");
  if (!response.ok) throw await toError(response);
}

/**
 * Change the signed-in user's password. The API then ends every other sign-in;
 * this one stays signed in. Throws ApiError (invalid_current_password, ...).
 */
export async function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  const response = await send("/api/session/password", "POST", {
    body: { current_password: currentPassword, new_password: newPassword },
  });
  if (response.status === 401) {
    onSignedOut();
    throw await toError(response);
  }
  if (!response.ok) throw await toError(response);
}

/** One of the user's signed-in sessions (GET /auth/sessions). */
export interface DeviceSession {
  id: string;
  device_name: string | null;
  platform: string | null;
  user_agent: string | null;
  ip_address: string | null;
  /** Roughly where the address is, in English; null when unknown. */
  city: string | null;
  country: string | null;
  created_at: string;
  last_used_at: string;
  /** True for the session this browser is using. */
  current: boolean;
}

/** The user's live sessions, most recently used first. */
export async function listDevices(): Promise<DeviceSession[]> {
  const response = await send("/api/session/devices", "GET");
  if (response.status === 401) onSignedOut();
  if (!response.ok) throw await toError(response);
  return ((await response.json()) as { items: DeviceSession[] }).items;
}

/** End another session of the user's. Throws ApiError (session_not_found, ...). */
export async function signOutDevice(id: string): Promise<void> {
  const response = await send(`/api/session/devices/${id}`, "DELETE");
  if (response.status === 401) onSignedOut();
  if (!response.ok) throw await toError(response);
}

/** The calls a visitor makes with no session, from a mailed link or the sign-in page. */
export type PublicAction =
  | "verify-email"
  | "forgot-password"
  | "reset-password"
  | "group-invitation-preview"
  | "invitation-preview";

/**
 * Call one of those through the admin server. The token or email goes in the
 * POST body only. Throws ApiError for any non-2xx answer.
 */
export async function publicCall<T = void>(action: PublicAction, body: Record<string, string>): Promise<T> {
  const response = await send(`/api/public/${action}`, "POST", { body });
  if (!response.ok) throw await toError(response);
  if (response.status === 204 || response.status === 202) return undefined as T;
  return (await response.json()) as T;
}

/** A same-site path to return to after signing in, or "/" for anything else. */
export function safeNextPath(value: string | null | undefined): string {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.includes("\\")) return "/";
  if (/[\u0000-\u001f\u007f]/.test(value)) return "/";
  return value;
}

/** Plain words for an error, for the UI. Never shows tokens or raw bodies. */
export function describeError(error: unknown): string {
  if (error instanceof TooManyItemsError) return "There are too many to list here (more than 2,000).";
  if (!(error instanceof ApiError)) return "Something went wrong. Try again.";
  const messages: Record<string, string> = {
    invalid_credentials: "The email or password is incorrect.",
    rate_limited: "Too many attempts. Wait a minute and try again.",
    api_unreachable: "The QRZA API can't be reached right now.",
    session_refresh_unavailable: "Your session can't be refreshed right now. Try again shortly.",
    service_unavailable: "The service is busy. Try again shortly.",
    forbidden: "You don't have permission to do that.",
    not_found: "That item doesn't exist or you can't see it.",
    category_exists: "A category with this name already exists.",
    validation_failed: "Some of the details aren't valid.",
    version_conflict: "Someone changed this since you opened it. Reload and try again.",
    settlements_exist: "Money has already been settled against this expense, so it can't be changed.",
    group_archived: "The group is archived, so nothing in it can be changed.",
    expense_reversed: "This expense has already been reversed.",
    comment_deleted: "That comment has been deleted.",
    invalid_parent: "That comment can't be replied to.",
    settlement_exceeds_outstanding: "That's more than is still owed, counting payments waiting for confirmation.",
    settlement_not_pending: "This payment has already been answered or cancelled.",
    debt_not_open: "This debt is already settled, written off or replaced.",
    pending_settlements_exist: "A payment on this debt is waiting for an answer. Confirm, reject or cancel it first.",
    debt_not_found: "That debt doesn't exist or you can't see it.",
    invalid_settlement: "That payment isn't valid for this debt.",
    not_settlement_recipient: "Only the person receiving this payment can answer it.",
    not_settlement_payer: "Only the person who recorded this payment can cancel it.",
    idempotency_key_reused: "An earlier try was already recorded with other details. Check the payments first.",
    token_invalid: "This link is invalid or has expired.",
    invitation_invalid: "This invitation is no longer valid. Ask for a new one.",
    email_not_verified: "Verify your email address first, then answer the invitation.",
    email_unverified: "Verify your email address first, then answer the invitation.",
    invitation_email_mismatch: "This invitation was sent to a different email address than the one you're signed in with.",
    already_workspace_member: "You're already a member of this workspace, so you can be added to the group directly.",
    email_unavailable: "This email cannot be used to create an account.",
    invalid_current_password: "The current password is incorrect.",
    account_deactivated: "This account is deactivated. Sign in on the sign-in page to reactivate it.",
    account_deletion_requested: "This account is going to be deleted. Sign in on the sign-in page to cancel that.",
    oversight_disabled:
      "Oversight is off for this workspace, so you can only open groups you take part in. The workspace Owner can turn it on in Settings.",
    invalid_period:
      "That period isn't valid. The start date must be before the end date, and a report covers at most 366 days.",
    report_timeout: "The report took too long. Try a shorter period.",
    too_many_exports: "You already have exports being prepared. Wait for them to finish, then try again.",
    reveal_rate_limited: "You've seen too many full account numbers in the last hour. Try again later.",
    reauthentication_required: "Confirm your password to make this change.",
    identity_already_linked: "That Google account is already linked to another QRZA user.",
    provider_already_linked: "A Google account is already linked to yours. Unlink it first to link another.",
    identity_not_found: "Google isn't linked to your account.",
    last_sign_in_method: LAST_SIGN_IN_METHOD,
    oauth_failed: "Linking with Google didn't work. Try again.",
    invalid_provider: "Choose a bank or wallet from the list.",
    invalid_iban: "Enter a valid Pakistani IBAN for the chosen bank (PK and 22 more characters).",
    invalid_account_number: "Enter a valid account number for the chosen bank or wallet.",
    duplicate_payment_account: "You've already added this account.",
    payment_account_limit: "You can keep up to 10 active payment accounts. Deactivate one first.",
    payment_account_deactivated: "This payment account is deactivated, so it can't be changed.",
    payment_account_not_found: "That payment account doesn't exist or you can't see it.",
    payment_account_unavailable: "This payment account can't be shown right now. Try again later.",
    file_type_not_allowed: "Only JPEG, PNG or WEBP pictures can be added.",
    file_too_large: "That file is over 10 MB. Choose a smaller one.",
    file_not_ready: "Still checking the file, try again shortly.",
    attachment_limit_reached: "No more files can be attached here: the limit is reached.",
    settlement_closed: "This payment was rejected or cancelled, so proofs can't be added.",
    storage_quota_exceeded: "This workspace has used up its file storage.",
    already_attached: "That file is already attached.",
    storage_unavailable: "The file couldn't be sent to storage. Try again shortly.",
    upload_expired: "The upload took too long. Try again.",
  };
  return messages[error.code] ?? error.detail ?? "Something went wrong. Try again.";
}
