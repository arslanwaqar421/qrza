/**
 * /api/v1/me: the signed-in person's own profile and workspaces, and their
 * password. Nothing here logs: answers carry personal data.
 */

import { session } from "../auth/session";
import { allPages } from "./paging";
import type { Locale, Profile } from "./types";
import type { Role } from "./workspaces";

export type ProfileChanges = {
  display_name?: string;
  /** E.164, such as +923001234567; null removes it. */
  phone_e164?: string | null;
  locale?: Locale;
};

/** One of the person's workspaces, with their role and unread notifications there. */
export type MyWorkspace = {
  id: string;
  type: "personal" | "organization";
  name: string;
  /** The logo, null for none. */
  logo_id?: string | null;
  base_currency: string;
  status: "active" | "archived";
  role: Role;
  unread_count: number;
  /** True when there are more unread than the API counts. */
  unread_more: boolean;
  /** The workspace the person opened last. */
  last_active: boolean;
};

export const LOCALE_OPTIONS: readonly { value: Locale; label: string }[] = [
  { value: "en", label: "English" },
  { value: "ur", label: "اردو (Urdu)" },
];

export function getProfile(signal?: AbortSignal): Promise<Profile> {
  return session.authorized<Profile>("/me", { signal });
}

/** Change only the fields given; the session then shows the new details. */
export async function updateProfile(changes: ProfileChanges): Promise<Profile> {
  const profile = await session.authorized<Profile>("/me", { method: "PATCH", body: changes });
  session.acceptProfile(profile);
  return profile;
}

/** Remember the workspace to open next time. */
export function setActiveWorkspace(workspaceId: string): Promise<void> {
  return session.authorized<void>("/me/active-workspace", {
    method: "PUT",
    body: { workspace_id: workspaceId },
  });
}

/** Mark the first-run welcome as done (a repeat keeps the first time). */
export function completeOnboarding(): Promise<void> {
  return session.authorized<void>("/me/onboarding/complete", { method: "POST" });
}

/**
 * Mark the first-run welcome as done and stop showing it at once. The profile
 * is read again in the background for the API's own time.
 */
export async function finishOnboarding(): Promise<void> {
  const before = session.getState();
  await completeOnboarding();
  const after = session.getState();
  if (before.status !== "signedIn" || after.status !== "signedIn") return;
  if (after.user.id !== before.user.id) return;
  session.updateUser({ ...after.user, onboarding_completed_at: new Date().toISOString() });
  void session.refreshUser().catch(() => undefined);
}

/** Every workspace of the person's, with unread counts, in the API's order. */
export function listMyWorkspaces(signal?: AbortSignal): Promise<MyWorkspace[]> {
  return allPages<MyWorkspace>("/me/workspaces", signal);
}

/**
 * Change the password. The API ends every other sign-in and stops this
 * session's access token; the next request refreshes it with the refresh
 * token, which stays valid.
 */
export async function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  await session.authorized<void>("/auth/password/change", {
    method: "POST",
    body: { current_password: currentPassword, new_password: newPassword },
  });
  session.expireAccessToken();
}

/** A count for a badge: null for none, "99+" when the API stopped counting. */
export function workspaceUnread(workspace: Pick<MyWorkspace, "unread_count" | "unread_more">): string | null {
  if (workspace.unread_more) return "99+";
  return workspace.unread_count > 0 ? String(workspace.unread_count) : null;
}

/**
 * Remember an opened workspace as the one to open next time, unless it already
 * is. Best effort: a failure only means the old choice stays.
 */
export async function rememberWorkspace(workspaceId: string): Promise<void> {
  const before = session.getState();
  if (before.status !== "signedIn" || before.user.last_active_workspace_id === workspaceId) return;
  await setActiveWorkspace(workspaceId);
  const after = session.getState();
  // Only for the person who opened it, if they are still signed in.
  if (after.status === "signedIn" && after.user.id === before.user.id) {
    session.updateUser({ ...after.user, last_active_workspace_id: workspaceId });
  }
}
