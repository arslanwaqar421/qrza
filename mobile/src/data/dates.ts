const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

/**
 * A calendar day from the API ("2026-12-18") as "18 Dec 2026", read from its
 * parts so no time zone can move it. Anything else is shown as it came.
 */
export function formatDay(day: string): string {
  const match = DAY.exec(day);
  const month = match ? MONTHS[Number(match[2]) - 1] : undefined;
  if (!match || !month) return day;
  return `${Number(match[3])} ${month} ${match[1]}`;
}

/** The device's local calendar day, as YYYY-MM-DD (not the UTC day). */
export function localToday(now: Date = new Date()): string {
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${String(now.getFullYear()).padStart(4, "0")}-${month}-${day}`;
}

/** A YYYY-MM-DD day moved by whole days, counted on the calendar alone. */
export function shiftDay(day: string, by: number): string {
  const match = DAY.exec(day);
  if (!match) return day;
  const moved = new Date(0);
  // setUTCFullYear, unlike Date.UTC, never reads a year below 100 as 19xx.
  moved.setUTCFullYear(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + by);
  const month = String(moved.getUTCMonth() + 1).padStart(2, "0");
  const date = String(moved.getUTCDate()).padStart(2, "0");
  return `${String(moved.getUTCFullYear()).padStart(4, "0")}-${month}-${date}`;
}

/** A calendar day as a list's heading: "Today", "Yesterday", then the date. */
export function dayHeading(day: string, today: string): string {
  if (day === today) return "Today";
  if (day === shiftDay(today, -1)) return "Yesterday";
  return formatDay(day);
}

/** How long ago a moment was: "just now", "5 min ago", "3 h ago", "2 d ago", then the date. */
export function formatAgo(iso: string, now: number = Date.now()): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return iso;
  const minutes = Math.floor((now - then) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 1440) return `${Math.floor(minutes / 60)} h ago`;
  if (minutes < 1440 * 7) return `${Math.floor(minutes / 1440)} d ago`;
  return formatMoment(iso);
}

/** A moment from the API (ISO 8601) as "18 Dec 2026, 14:05" in the device's time zone. */
export function formatMoment(iso: string): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return iso;
  const hours = String(when.getHours()).padStart(2, "0");
  const minutes = String(when.getMinutes()).padStart(2, "0");
  return `${when.getDate()} ${MONTHS[when.getMonth()]} ${when.getFullYear()}, ${hours}:${minutes}`;
}
