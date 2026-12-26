/**
 * The signed-in person's sessions (/api/v1/auth/sessions): one per device that
 * is signed in, with a readable name for each.
 */

import { session } from "../auth/session";
import { segment } from "./http";

export type DeviceSession = {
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
  current: boolean;
};

export async function listSessions(signal?: AbortSignal): Promise<DeviceSession[]> {
  return (await session.authorized<{ items: DeviceSession[] }>("/auth/sessions", { signal })).items;
}

export async function signOutSession(id: string): Promise<void> {
  await session.authorized(`/auth/sessions/${segment(id)}`, { method: "DELETE" });
}

// Order matters: most browsers also name the ones they are built on.
const BROWSERS: [RegExp, string][] = [
  [/Edg(e|A|iOS)?\//, "Edge"],
  [/OPR\//, "Opera"],
  [/SamsungBrowser\//, "Samsung Internet"],
  [/(Firefox|FxiOS)\//, "Firefox"],
  [/(Chrome|CriOS)\//, "Chrome"],
  [/Version\/.*Safari\//, "Safari"],
];

// iPhones say "like Mac OS X" and Android says "Linux", so those come first.
const SYSTEMS: [RegExp, string][] = [
  [/iPhone/, "iPhone"],
  [/iPad/, "iPad"],
  [/Android/, "Android"],
  [/Windows/, "Windows"],
  [/Macintosh|Mac OS X/, "macOS"],
  [/CrOS/, "ChromeOS"],
  [/Linux/, "Linux"],
];

function firstMatch(table: [RegExp, string][], value: string): string | undefined {
  return table.find(([pattern]) => pattern.test(value))?.[1];
}

/** What to call a session: its device name, else what its user agent gives away. */
export function deviceLabel(item: Pick<DeviceSession, "device_name" | "user_agent">): string {
  const name = item.device_name?.trim();
  if (name) return name;
  const agent = item.user_agent ?? "";
  if (agent.startsWith("Mozilla/")) {
    const browser = firstMatch(BROWSERS, agent);
    const system = firstMatch(SYSTEMS, agent);
    if (browser && system) return `${browser} on ${system}`;
  } else if (/CFNetwork\/.*Darwin\//.test(agent)) {
    // The default agents of the app's own HTTP stacks.
    return "QRZA app on iPhone or iPad";
  } else if (/^okhttp\//.test(agent)) {
    return "QRZA app on Android";
  }
  return "Unknown device";
}

/** Where a session was last used, e.g. "Near Lahore, Pakistan", or null when unknown. */
export function placeLabel(item: Pick<DeviceSession, "city" | "country">): string | null {
  if (item.city) return `Near ${[item.city, item.country].filter(Boolean).join(", ")}`;
  return item.country ? `In ${item.country}` : null;
}
