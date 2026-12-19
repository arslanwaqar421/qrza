/** A timestamp from the API as YYYY-MM-DD in the viewer's own time zone. */
export function localDate(timestamp: string): string {
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? timestamp.slice(0, 10) : date.toLocaleDateString("en-CA");
}
