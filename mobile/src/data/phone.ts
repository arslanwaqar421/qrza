/** Phone numbers as the API takes them: E.164, a plus and 8 to 15 digits not starting with 0. */

const E164 = /^\+[1-9][0-9]{7,14}$/;

/** The number with spaces, dashes, dots and brackets taken out; null when empty. */
export function toE164(value: string): string | null {
  const cleaned = value.replace(/[\s\-().]/g, "");
  return cleaned === "" ? null : cleaned;
}

/** Why the number can't be sent, or undefined when it can (an empty one removes it). */
export function phoneError(value: string): string | undefined {
  const cleaned = toE164(value);
  if (cleaned === null) return undefined;
  if (!E164.test(cleaned)) return "Enter the number with its country code, like +923001234567.";
  return undefined;
}
