/**
 * Push notifications on this phone, through the Expo push service.
 *
 * - Push needs the EAS project id at build time (app config
 *   `extra.eas.projectId`, set by `eas init` / `eas build`). Without one, or
 *   off iOS and Android, push is "unavailable" and nothing here calls the
 *   notifications module: the in-app inbox still works.
 * - The permission is asked only when the person turns push on themselves
 *   (`enablePush({ ask: true })`), never at launch. When it was granted before,
 *   the token is registered quietly once per sign-in and app run.
 * - The device id the API gives back is kept so signing out can remove it
 *   (the API also removes it when that sign-in ends). Pushes carry ids only,
 *   so nothing personal is read from them here.
 */

import Constants from "expo-constants";
import * as Notifications from "expo-notifications";
import { AndroidImportance } from "expo-notifications";
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";

import { registerPushDevice, removePushDevice, type PushPlatform } from "../api/notifications";
import { session } from "../auth/session";
import { isUuid } from "../data/ids";

const DEVICE_KEY = "qrza.push_device_id";
const STORE_OPTIONS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
};
const ANDROID_CHANNEL = "default";

/** The format the API accepts, as it checks it. */
const PUSH_TOKEN = /^Expo(nent)?PushToken\[[A-Za-z0-9_-]{1,128}\]$/;
const APP_VERSION = /^[0-9A-Za-z][0-9A-Za-z.+_-]{0,31}$/;

/** The EAS project id from the build's config, or null when there is none. */
export function easProjectId(): string | null {
  const extra = Constants.expoConfig?.extra as { eas?: { projectId?: unknown } } | undefined;
  const raw = extra?.eas?.projectId ?? Constants.easConfig?.projectId;
  return isUuid(raw) ? raw : null;
}

function pushPlatform(): PushPlatform | null {
  return Platform.OS === "ios" || Platform.OS === "android" ? Platform.OS : null;
}

/** Whether this build can receive pushes at all. */
export function pushConfigured(): boolean {
  return pushPlatform() !== null && easProjectId() !== null;
}

function appVersion(): string {
  const version = Constants.expoConfig?.version;
  return typeof version === "string" && APP_VERSION.test(version) ? version : "0.0.0";
}

export type PushStatus =
  /** This build can't receive pushes (no EAS project id, or not a phone). */
  | "unavailable"
  /** Not asked yet: the person can turn it on. */
  | "ask"
  /** Refused, and the system won't ask again: only the phone's settings can turn it on. */
  | "blocked"
  /** Allowed, and registered with QRZA for this sign-in. */
  | "on"
  /** Allowed, but registering failed (offline, or the push service): try again later. */
  | "failed";

/** What was registered in this app run, for which person. */
let registered: { userId: string; token: string; deviceId: string } | null = null;
let starting: Promise<PushStatus> | null = null;

function signedInUserId(): string | null {
  const state = session.getState();
  return state.status === "signedIn" ? state.user.id : null;
}

async function ensureAndroidChannel(): Promise<void> {
  // Android 13+ shows no permission prompt until a channel exists.
  if (Platform.OS !== "android") return;
  await Notifications.setNotificationChannelAsync(ANDROID_CHANNEL, {
    name: "Notifications",
    importance: AndroidImportance.HIGH,
  });
}

/** Where push permission stands, without asking. */
export async function pushStatus(): Promise<PushStatus> {
  if (!pushConfigured()) return "unavailable";
  try {
    const permission = await Notifications.getPermissionsAsync();
    if (permission.granted) {
      const userId = signedInUserId();
      return registered !== null && registered.userId === userId ? "on" : "failed";
    }
    return permission.canAskAgain ? "ask" : "blocked";
  } catch {
    return "unavailable";
  }
}

/**
 * Register this phone for pushes. With `ask`, the system prompt is shown if
 * it may be; without, only an earlier grant counts. Never throws.
 */
export function enablePush({ ask }: { ask: boolean }): Promise<PushStatus> {
  starting ??= run(ask).finally(() => {
    starting = null;
  });
  return starting;
}

async function run(ask: boolean): Promise<PushStatus> {
  const platform = pushPlatform();
  const projectId = easProjectId();
  const userId = signedInUserId();
  if (platform === null || projectId === null || userId === null) return "unavailable";
  try {
    await ensureAndroidChannel();
    let permission = await Notifications.getPermissionsAsync();
    if (!permission.granted && ask && permission.canAskAgain) {
      permission = await Notifications.requestPermissionsAsync();
    }
    if (!permission.granted) return permission.canAskAgain ? "ask" : "blocked";

    const { data: token } = await Notifications.getExpoPushTokenAsync({ projectId });
    if (typeof token !== "string" || !PUSH_TOKEN.test(token)) return "failed";
    if (registered?.userId === userId && registered.token === token) return "on";

    const device = await registerPushDevice({
      expo_push_token: token,
      platform,
      app_version: appVersion(),
    });
    // Signed out (or someone else signed in) while registering: the API drops
    // that sign-in's devices itself, so nothing is kept here.
    if (signedInUserId() !== userId || !isUuid(device.id)) return "failed";
    registered = { userId, token, deviceId: device.id };
    await SecureStore.setItemAsync(DEVICE_KEY, device.id, STORE_OPTIONS);
    return "on";
  } catch {
    return "failed";
  }
}

/** Take every QRZA notification off the screen and clear the app badge. */
async function clearShown(): Promise<void> {
  if (!pushConfigured()) return;
  await Notifications.dismissAllNotificationsAsync().catch(() => undefined);
  await Notifications.setBadgeCountAsync(0).catch(() => undefined);
}

/**
 * On sign-out: forget the registration, take this sign-in's notifications off
 * the screen and remove the device from the API when a token allows it.
 */
async function onSignOut(accessToken: string | null): Promise<void> {
  const deviceId =
    registered?.deviceId ??
    (await SecureStore.getItemAsync(DEVICE_KEY, STORE_OPTIONS).catch(() => null));
  registered = null;
  await SecureStore.deleteItemAsync(DEVICE_KEY, STORE_OPTIONS).catch(() => undefined);
  await clearShown();
  if (accessToken && isUuid(deviceId)) await removePushDevice(deviceId, accessToken);
}

/**
 * Wire push up for the app's lifetime: how a push shows while the app is
 * open, and the sign-out clean-up. Returns the undo, for tests.
 */
export function startPush(): () => void {
  const stopSignOut = session.onSignOut(onSignOut);
  let wasSignedIn = session.getState().status === "signedIn";
  const stopState = session.subscribe(() => {
    const signedIn = session.getState().status === "signedIn";
    if (!signedIn) {
      // A session that ended without a sign-out (an expired refresh token)
      // registers again at the next sign-in.
      registered = null;
      // Whoever uses the phone next sees none of the ended sign-in's pushes.
      if (wasSignedIn) void clearShown();
    }
    wasSignedIn = signedIn;
  });
  if (pushConfigured()) {
    Notifications.setNotificationHandler({
      handleNotification: async () => ({
        shouldShowBanner: true,
        shouldShowList: true,
        shouldPlaySound: false,
        shouldSetBadge: false,
      }),
    });
  }
  return () => {
    stopSignOut();
    stopState();
    if (pushConfigured()) Notifications.setNotificationHandler(null);
  };
}

/** For tests: forget what this app run registered. */
export function resetPushForTests(): void {
  registered = null;
  starting = null;
}
