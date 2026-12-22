/**
 * Which app this is, for the API (API spec 1.4): every request carries
 * `X-Client: ios/1.4.0` or `android/1.4.0`, the build's version from the app
 * config. The API logs it and answers an outdated build with
 * `X-Client-Update: recommended`, which the home screen shows once per run.
 */

import Constants from "expo-constants";
import { Platform } from "react-native";

const VERSION = /^(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})$/;

/** The X-Client value, or null off iOS and Android or without a plain version. */
export function clientHeader(os: string, version: unknown): string | null {
  if (os !== "ios" && os !== "android") return null;
  return typeof version === "string" && VERSION.test(version) ? `${os}/${version}` : null;
}

export const X_CLIENT = clientHeader(Platform.OS, Constants.expoConfig?.version);

let updateRecommended = false;
const listeners = new Set<() => void>();

/** Note the API's answer header; once it recommends an update, that stays for this run. */
export function noteClientUpdate(value: string | null): void {
  if (updateRecommended || value !== "recommended") return;
  updateRecommended = true;
  for (const listener of listeners) listener();
}

export function isUpdateRecommended(): boolean {
  return updateRecommended;
}

export function subscribeClientUpdate(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
