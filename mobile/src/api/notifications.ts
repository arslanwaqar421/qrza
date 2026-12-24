/**
 * The signed-in user's notifications, push devices and notification
 * preferences (/api/v1/me/...).
 */

import { session } from "../auth/session";
import { request, segment } from "./http";
import type { CursorPage } from "./paging";

export type NotificationCategory =
  | "expense_added"
  | "expense_changed"
  | "comment"
  | "settlement_pending"
  | "settlement_confirmed"
  | "settlement_rejected"
  | "invitation"
  | "role_changed"
  | "ownership_transfer"
  | "security"
  | "recurring_failed";

/**
 * One notification. `title` and `body` are plain text from fixed templates:
 * shown as text, never as markup.
 */
export type AppNotification = {
  id: string;
  workspace_id: string | null;
  category: string;
  title: string;
  body: string;
  entity_type: string | null;
  entity_id: string | null;
  data: Record<string, unknown>;
  read_at: string | null;
  created_at: string;
};

/** Unread notifications; `count` stops at 99 and `more` says there are more. */
export type UnreadCount = { count: number; more: boolean };

/** One page of the inbox. */
export const NOTIFICATION_PAGE_LIMIT = 50;

/**
 * The newest notifications across workspaces, a page at a time: the first
 * page, or the one after `cursor` (a page's `next_cursor`).
 */
export function listNotifications(
  signal?: AbortSignal,
  cursor: string | null = null,
  limit = NOTIFICATION_PAGE_LIMIT,
): Promise<CursorPage<AppNotification>> {
  return session.authorized<CursorPage<AppNotification>>("/me/notifications", {
    query: cursor ? { limit, cursor } : { limit },
    signal,
  });
}

export function unreadCount(signal?: AbortSignal): Promise<UnreadCount> {
  return session.authorized<UnreadCount>("/me/notifications/unread-count", { signal });
}

export function markNotificationRead(notificationId: string): Promise<void> {
  return session.authorized<void>(`/me/notifications/${segment(notificationId)}/read`, {
    method: "POST",
  });
}

export function markAllNotificationsRead(): Promise<void> {
  return session.authorized<void>("/me/notifications/read-all", { method: "POST" });
}

export type NotificationChannels = { in_app: boolean; push: boolean; email: boolean };

/** One row of the preference matrix. `category` is a string: the API may add types. */
export type NotificationPreference = {
  category: string;
  /** Always delivered on every channel; the API ignores a preference for it. */
  mandatory: boolean;
  channels: NotificationChannels;
};

export type NotificationPreferences = { items: NotificationPreference[] };

/** What the PUT takes for each category: no `mandatory`, the API refuses extra fields. */
export type NotificationPreferenceChange = {
  category: string;
  channels: NotificationChannels;
};

export function getNotificationPreferences(signal?: AbortSignal): Promise<NotificationPreferences> {
  return session.authorized<NotificationPreferences>("/me/notification-preferences", { signal });
}

/** Replace the whole matrix: every category once, each with every channel. */
export function saveNotificationPreferences(
  items: NotificationPreferenceChange[],
): Promise<NotificationPreferences> {
  return session.authorized<NotificationPreferences>("/me/notification-preferences", {
    method: "PUT",
    // Rebuilt field by field, so a whole loaded row can't leak `mandatory` into the body.
    body: {
      items: items.map(({ category, channels }) => ({
        category,
        channels: { in_app: channels.in_app, push: channels.push, email: channels.email },
      })),
    },
  });
}

export type PushPlatform = "ios" | "android";

export type PushDevice = {
  id: string;
  platform: string;
  app_version: string;
  created_at: string;
};

/** Register this phone's Expo push token for the current sign-in. */
export function registerPushDevice(body: {
  expo_push_token: string;
  platform: PushPlatform;
  app_version: string;
}): Promise<PushDevice> {
  return session.authorized<PushDevice>("/me/push-devices", { method: "POST", body });
}

/** How long removing a device at sign-out may take: revoking the sign-in waits on it. */
export const REMOVE_DEVICE_TIMEOUT_MS = 5_000;

/**
 * Remove a push device with a given access token. It is called while signing
 * out, after the session has already ended on this phone, so it can't go
 * through `session.authorized`. It gives up after a short timeout, so the
 * logout call that follows is never held up for long.
 */
export function removePushDevice(deviceId: string, accessToken: string): Promise<void> {
  return request<void>(`/me/push-devices/${segment(deviceId)}`, {
    method: "DELETE",
    accessToken,
    timeoutMs: REMOVE_DEVICE_TIMEOUT_MS,
  });
}
