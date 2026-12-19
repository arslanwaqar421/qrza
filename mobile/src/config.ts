/**
 * Base URL of the QRZA API, from EXPO_PUBLIC_QRZA_API_URL (see .env.example).
 *
 * On a phone running Expo Go, localhost is the phone itself: use your computer's
 * LAN address instead, for example http://192.168.1.20:8000.
 *
 * Release builds only talk to an https API, because tokens and passwords travel
 * on every request; plain http is allowed while developing.
 */
export function resolveApiUrl(raw: string | undefined, isDev: boolean): string {
  const value = (raw ?? "http://localhost:8000").trim();
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error("EXPO_PUBLIC_QRZA_API_URL is not a valid URL");
  }
  if (url.protocol !== "https:" && !(isDev && url.protocol === "http:")) {
    throw new Error("EXPO_PUBLIC_QRZA_API_URL must use https outside development");
  }
  if (url.username || url.password || /[?#]/.test(value)) {
    throw new Error("EXPO_PUBLIC_QRZA_API_URL must not carry credentials, a query or a fragment");
  }
  return `${url.origin}${url.pathname}`.replace(/\/+$/, "");
}

export const API_URL = resolveApiUrl(process.env.EXPO_PUBLIC_QRZA_API_URL, __DEV__);
