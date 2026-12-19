/**
 * Push notifications on this phone, through the Expo push service.
 *
 * - Push needs the EAS project id at build time (app config
 *   `extra.eas.projectId`, set by `eas init` / `eas build`), and on Android
 *   also Firebase Cloud Messaging (the build's google-services.json, which
 *   app.config.ts marks with `extra.androidPush`). Without them, or off iOS and
 *   Android, push is "unavailable" and nothing here calls the notifications
 *   module: the in-app inbox still works.
 * - The permission is asked only when the person turns push on themselves
 *   (`enablePush({ ask: true })`), never at launch. When it was granted before,
 *   the token is registered quietly once per sign-in and app run; after a
 *   failure it is not retried quietly for a while (the API limits
 *   registrations), only when the person asks.
 * - The device id the API gives back is kept so signing out can remove it
 *   (the API also stops pushing to a sign-in once it ends). When signing out
 *   can't reach the API, the phone unregisters from push instead, so Expo
 *   reports the token gone and the API drops it; the next sign-in registers
 *   again. While nobody is signed in, a push that arrives with the app open
 *   is not shown, and a tapped one is not opened for whoever signs in next.
 * - Pushes are opened from the ids in their data only.
 */

import Constants from "expo-constants";
import * as Notifications from "expo-notifications";
import { AndroidImportance } from "expo-notifications";
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";

import { registerPushDevice, removePushDevice, type PushPlatform } from "../api/notifications";
import { session, type SignOutFinish } from "../auth/session";
import { isUuid } from "../data/ids";

const DEVICE_KEY = "qrza.push_device_id";
const STORE_OPTIONS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
};
const ANDROID_CHANNEL = "default";

/** The format the API accepts, as it checks it. */
const PUSH_TOKEN = /^Expo(nent)?PushToken\[[A-Za-z0-9_-]{1,128}\]$/;
const APP_VERSION = /^[0-9A-Za-z][0-9A-Za-z.+_-]{0,31}$/;

/** After a failed registration, quiet retries (on launch or opening the inbox) wait this long. */
export const QUIET_RETRY_MS = 15 * 60_000;
/** A tapped push is opened only this long after this app run first saw it. */
export const LAUNCH_RESPONSE_MAX_AGE_MS = 2 * 60_000;

/** The EAS project id from the build's config, or null when there is none. */
export function easProjectId(): string | null {
  const extra = Constants.expoConfig?.extra as { eas?: { projectId?: unknown } } | undefined;
  const raw = extra?.eas?.projectId ?? Constants.easConfig?.projectId;
  return isUuid(raw) ? raw : null;
}

function pushPlatform(): PushPlatform | null {
  return Platform.OS === "ios" || Platform.OS === "android" ? Platform.OS : null;
}

/** Whether the build has Firebase Cloud Messaging, which push on Android needs. */
function androidPushBuilt(): boolean {
  const extra = Constants.expoConfig?.extra as { androidPush?: unknown } | undefined;
  return extra?.androidPush === true;
}

/** Whether this build can receive pushes at all. */
export function pushConfigured(): boolean {
  const platform = pushPlatform();
  if (platform === null || easProjectId() === null) return false;
  return platform === "ios" || androidPushBuilt();
}

function appVersion(): string {
  const version = Constants.expoConfig?.version;
  return typeof version === "string" && APP_VERSION.test(version) ? version : "0.0.0";
}

export type PushStatus =
  /** This build can't receive pushes (no EAS project id, no FCM on Android, or not a phone). */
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
/** The last failed registration, so quiet retries wait (see QUIET_RETRY_MS). */
let lastFailure: { userId: string; at: number } | null = null;
/** A sign-out's unregistering from push, which a new registration waits for. */
let unregistering: Promise<void> = Promise.resolve();
/** A sign-out's removal of the saved device id, which a new save waits for. */
let forgetting: Promise<unknown> = Promise.resolve();
/** The tapped push this app run has seen, and when it first saw it. */
let launch: { id: string; seenAt: number } | null = null;

function signedInUserId(): string | null {
  const state = session.getState();
  return state.status === "signedIn" ? state.user.id : null;
}

/** Nobody is signed in (loading doesn't count: a saved sign-in may come back). */
function signedOut(): boolean {
  const status = session.getState().status;
  return status === "signedOut" || status === "unreachable";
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
  if (!ask && lastFailure !== null) {
    const recent = Date.now() - lastFailure.at < QUIET_RETRY_MS;
    if (recent && lastFailure.userId === signedInUserId()) return Promise.resolve("failed");
  }
  starting ??= run(ask)
    .then((status) => {
      const userId = signedInUserId();
      if (status === "failed" && userId !== null) lastFailure = { userId, at: Date.now() };
      if (status === "on") lastFailure = null;
      return status;
    })
    .finally(() => {
      starting = null;
    });
  return starting;
}

async function run(ask: boolean): Promise<PushStatus> {
  const platform = pushPlatform();
  const projectId = easProjectId();
  const userId = signedInUserId();
  if (platform === null || projectId === null || userId === null) return "unavailable";
  // Android without FCM: getting a token would only throw.
  if (!pushConfigured()) return "unavailable";
  try {
    await ensureAndroidChannel();
    let permission = await Notifications.getPermissionsAsync();
    if (!permission.granted && ask && permission.canAskAgain) {
      permission = await Notifications.requestPermissionsAsync();
    }
    if (!permission.granted) return permission.canAskAgain ? "ask" : "blocked";

    // A sign-out that is still unregistering would take the new token away.
    await unregistering;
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
    await forgetting;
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

/** Stop this phone receiving pushes until it registers again. */
function unregister(): Promise<void> {
  unregistering = Notifications.unregisterForNotificationsAsync().catch(() => undefined);
  return unregistering;
}

/**
 * On sign-out, called as it starts: forget this sign-in's registration at
 * once, while no newer sign-in can have registered yet. The rest runs once an
 * access token for the ended sign-in is known (or isn't): remove the device
 * from the API with it, or else unregister the phone from push so the API
 * drops the token when Expo reports it gone. A newer sign-in's registration is
 * never touched.
 */
function onSignOut(): SignOutFinish {
  const captured = registered?.deviceId ?? null;
  registered = null;
  lastFailure = null;
  // The id saved by an earlier app run, read before it is removed.
  const saved: Promise<string | null> = (
    captured ? Promise.resolve(null) : SecureStore.getItemAsync(DEVICE_KEY, STORE_OPTIONS)
  ).catch(() => null);
  const removal = saved.then(() =>
    SecureStore.deleteItemAsync(DEVICE_KEY, STORE_OPTIONS).catch(() => undefined),
  );
  forgetting = removal;
  return async (accessToken, ended) => {
    const deviceId = captured ?? (await saved);
    await removal;
    let removed = false;
    if (accessToken && isUuid(deviceId) && deviceId !== registered?.deviceId) {
      try {
        await removePushDevice(deviceId, accessToken);
        removed = true;
      } catch {
        // Offline, or it timed out: unregister below instead.
      }
    }
    if (!removed && !ended.superseded() && pushConfigured()) await unregister();
  };
}

/** Note the push that launched the app, so its age can be told later. */
function noteLaunchResponse(): void {
  try {
    const last = Notifications.getLastNotificationResponse();
    if (last) launch = { id: last.notification.request.identifier, seenAt: Date.now() };
  } catch {
    // No launch response to read.
  }
}

/** Forget a tapped push so nobody opens it later. */
function dropLaunchResponse(): void {
  launch = null;
  try {
    Notifications.clearLastNotificationResponse();
  } catch {
    // Nothing to clear.
  }
}

/**
 * The tapped push to open now that someone is signed in, or null. A push
 * this app run first saw more than LAUNCH_RESPONSE_MAX_AGE_MS ago is dropped,
 * and so is one tapped while nobody was signed in (see startPush).
 */
export function takeLaunchResponse(): Notifications.NotificationResponse | null {
  if (!pushConfigured() || signedInUserId() === null) return null;
  let last: Notifications.NotificationResponse | null;
  try {
    last = Notifications.getLastNotificationResponse();
  } catch {
    return null;
  }
  if (!last) return null;
  const id = last.notification.request.identifier;
  const now = Date.now();
  if (launch?.id !== id) launch = { id, seenAt: now };
  if (now - launch.seenAt > LAUNCH_RESPONSE_MAX_AGE_MS) {
    dropLaunchResponse();
    return null;
  }
  return last;
}

/**
 * Wire push up for the app's lifetime: how a push shows while the app is
 * open, the sign-out clean-up, and dropping pushes tapped while nobody is
 * signed in. Returns the undo, for tests.
 */
export function startPush(): () => void {
  const configured = pushConfigured();
  const stopSignOut = session.onSignOut(onSignOut);
  let wasSignedIn = session.getState().status === "signedIn";
  const stopState = session.subscribe(() => {
    const signedIn = session.getState().status === "signedIn";
    if (!signedIn) {
      // A session that ended without a sign-out (an expired refresh token)
      // registers again at the next sign-in; the API no longer pushes to it.
      registered = null;
      lastFailure = null;
      // Whoever uses the phone next sees none of the ended sign-in's pushes.
      if (wasSignedIn) void clearShown();
      if (configured && signedOut()) dropLaunchResponse();
    }
    wasSignedIn = signedIn;
  });
  if (!configured) {
    return () => {
      stopSignOut();
      stopState();
    };
  }
  noteLaunchResponse();
  const responses = Notifications.addNotificationResponseReceivedListener((response) => {
    if (signedOut()) {
      dropLaunchResponse();
      return;
    }
    const id = response.notification.request.identifier;
    if (launch?.id !== id) launch = { id, seenAt: Date.now() };
  });
  Notifications.setNotificationHandler({
    handleNotification: async () => {
      // Never show a push on screen while nobody is signed in.
      const show = session.getState().status === "signedIn";
      return {
        shouldShowBanner: show,
        shouldShowList: show,
        shouldPlaySound: false,
        shouldSetBadge: false,
      };
    },
  });
  return () => {
    stopSignOut();
    stopState();
    responses.remove();
    Notifications.setNotificationHandler(null);
  };
}

/** For tests: forget what this app run registered. */
export function resetPushForTests(): void {
  registered = null;
  starting = null;
  lastFailure = null;
  unregistering = Promise.resolve();
  forgetting = Promise.resolve();
  launch = null;
}
