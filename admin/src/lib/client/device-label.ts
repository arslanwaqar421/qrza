/**
 * Browser and operating system names read from a User-Agent. Order matters:
 * most browsers also claim to be Chrome or Safari, and iOS claims "Mac OS X".
 */
const BROWSERS: [RegExp, string][] = [
  [/Edg(e|A|iOS)?\//, "Edge"],
  [/OPR\/|OPiOS\//, "Opera"],
  [/SamsungBrowser\//, "Samsung Internet"],
  [/Firefox\/|FxiOS\//, "Firefox"],
  [/Chrome\/|CriOS\//, "Chrome"],
  [/Version\/[\d.]+ .*Safari\//, "Safari"],
];

const SYSTEMS: [RegExp, string][] = [
  [/iPhone|iPad|iPod/, "iOS"],
  [/Android/, "Android"],
  [/Windows/, "Windows"],
  [/Mac OS X|Macintosh/, "macOS"],
  [/CrOS/, "ChromeOS"],
  [/Linux/, "Linux"],
];

/** What to call a session: its device name, else "Chrome on macOS" from the User-Agent. */
export function deviceLabel(session: { device_name: string | null; user_agent: string | null }): string {
  if (session.device_name) return session.device_name;
  const agent = session.user_agent ?? "";
  // The mobile app: the default agents of its own HTTP stacks, as the app itself reads them.
  if (/^(?!Mozilla\/).*CFNetwork\/.*Darwin\//.test(agent)) return "QRZA app on iPhone or iPad";
  if (/^okhttp\//.test(agent)) return "QRZA app on Android";
  const browser = BROWSERS.find(([pattern]) => pattern.test(agent))?.[1];
  const system = SYSTEMS.find(([pattern]) => pattern.test(agent))?.[1];
  if (browser && system) return `${browser} on ${system}`;
  return browser ?? system ?? "Unknown device";
}

/** Where a session was last used, e.g. "Near Lahore, Pakistan", or null when unknown. */
export function placeLabel(session: { city: string | null; country: string | null }): string | null {
  if (session.city) return `Near ${[session.city, session.country].filter(Boolean).join(", ")}`;
  return session.country ? `In ${session.country}` : null;
}
