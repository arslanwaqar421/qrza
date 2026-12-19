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

/** A moment from the API (ISO 8601) as "18 Dec 2026, 14:05" in the device's time zone. */
export function formatMoment(iso: string): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return iso;
  const hours = String(when.getHours()).padStart(2, "0");
  const minutes = String(when.getMinutes()).padStart(2, "0");
  return `${when.getDate()} ${MONTHS[when.getMonth()]} ${when.getFullYear()}, ${hours}:${minutes}`;
}
