/** A timestamp from the API as YYYY-MM-DD in the viewer's own time zone. */
export function localDate(timestamp: string): string {
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? timestamp.slice(0, 10) : date.toLocaleDateString("en-CA");
}

/** A timestamp from the API as YYYY-MM-DD HH:MM in the viewer's own time zone. */
export function localDateTime(timestamp: string): string {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return timestamp.slice(0, 10);
  return `${localDate(timestamp)} ${date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`;
}

const WORDS = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const MINUTE_MS = 60_000;

/** "just now", "5 minutes ago", "2 hours ago", "yesterday", "4 days ago", then the date. */
export function timeAgo(timestamp: string, now = new Date()): string {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return timestamp;
  const minutes = Math.floor((now.getTime() - date.getTime()) / MINUTE_MS);
  if (minutes < 1) return "just now";
  if (minutes < 60) return WORDS.format(-minutes, "minute");
  // Counted in calendar days of the viewer, so last night is "yesterday".
  const day = (d: Date) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((day(now) - day(date)) / 86_400_000);
  if (days === 0) return WORDS.format(-Math.floor(minutes / 60), "hour");
  if (days < 7) return WORDS.format(-days, "day");
  return localDate(timestamp);
}
