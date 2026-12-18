/** Checks shared by names and descriptions, matching the API's text rules. */

const CONTROL = /\p{C}/u;

/** A required one-line name, counted in code points like the API. */
export function nameError(value: string, max: number): string | undefined {
  const name = value.trim();
  if (!name) return "Enter a name.";
  if ([...name].length > max) return `Use at most ${max} characters.`;
  if (CONTROL.test(name)) return "Remove hidden or control characters.";
  return undefined;
}

/** An optional description. */
export function descriptionError(value: string, max: number): string | undefined {
  const text = value.trim();
  if ([...text].length > max) return `Use at most ${max} characters.`;
  // Line breaks are control characters too, and the API refuses them.
  if (CONTROL.test(text)) return "Use one line, without hidden characters.";
  return undefined;
}

/** Line breaks as the API keeps them: "\r\n" and "\r" read as "\n", outer space trimmed. */
export function cleanMultiline(value: string): string {
  return value.replace(/\r\n?/g, "\n").trim();
}

/** A required reason of several lines; line breaks are the only control characters allowed. */
export function reasonError(value: string, max: number): string | undefined {
  const text = cleanMultiline(value);
  if (!text) return "Enter a reason.";
  if ([...text].length > max) return `Use at most ${max} characters.`;
  if (CONTROL.test(text.replace(/\n/g, ""))) return "Remove hidden or control characters.";
  return undefined;
}
