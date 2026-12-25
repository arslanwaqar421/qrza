/**
 * Email verification and password reset. Tokens go in the request body only,
 * never in a URL, and are never logged.
 */

import { session } from "../auth/session";
import { request } from "./http";

/** Verify the email the token was mailed to. No sign-in needed. */
export function verifyEmail(token: string): Promise<void> {
  return request<void>("/auth/email/verify", { method: "POST", body: { token } });
}

/** Send the signed-in person a new verification mail (nothing if already verified). */
export function resendVerification(): Promise<void> {
  return session.authorized<void>("/auth/email/resend-verification", { method: "POST" });
}

/**
 * Ask for a password reset mail. The API answers the same whether or not an
 * account uses the email, so the answer says nothing about who has an account.
 */
export function forgotPassword(email: string): Promise<void> {
  return request<void>("/auth/password/forgot", { method: "POST", body: { email } });
}

/** Set a new password with the token from the reset mail; every session ends. */
export function resetPassword(token: string, newPassword: string): Promise<void> {
  return request<void>("/auth/password/reset", {
    method: "POST",
    body: { token, new_password: newPassword },
  });
}

/**
 * Deactivate the signed-in person's own account. Resolves once the API has
 * accepted (202) and this device is signed out; an `open_balances` refusal
 * (409) leaves the session as it was.
 */
export function deactivateAccount(): Promise<void> {
  return session.deactivate();
}

/**
 * Ask for the signed-in person's own account to be deleted; resolves to when that
 * happens, with this device signed out. A refusal leaves the session as it was.
 */
export function requestDeletion(): Promise<string> {
  return session.requestDeletion();
}
