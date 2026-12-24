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
