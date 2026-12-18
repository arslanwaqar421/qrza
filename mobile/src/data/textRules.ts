/** Checks shared by names and descriptions, matching the API's text rules. */

/**
 * Workspace and group names and descriptions: the API refuses every "C"
 * category character there, format characters (Cf) included.
 */
const CONTROL = /\p{C}/u;

/**
 * Expense text (titles, descriptions, reasons): the API refuses control,
 * surrogate, private-use and unassigned characters and the bidi embeddings,
 * overrides and isolates, but allows other format characters, such as the
 * zero-width non-joiner Urdu needs (U+200C) and the joiner in emoji (U+200D).
 */
const EXPENSE_CONTROL = /[\p{Cc}\p{Cs}\p{Co}\p{Cn}\u202A-\u202E\u2066-\u2069]/u;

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
  if (EXPENSE_CONTROL.test(text.replace(/\n/g, ""))) return "Remove hidden or control characters.";
  return undefined;
}

/** A required one-line expense title: no line breaks, the expense control-character rule. */
export function expenseTitleError(value: string, max: number): string | undefined {
  const title = value.trim();
  if (!title) return "Enter a title.";
  if ([...title].length > max) return `Use at most ${max} characters.`;
  // Line breaks are control characters, refused in a one-line title.
  if (EXPENSE_CONTROL.test(title)) return "Use one line, without hidden characters.";
  return undefined;
}

/**
 * Optional expense text of several lines (a description, or an edit's reason):
 * line breaks are the only control characters allowed.
 */
export function expenseNotesError(value: string, max: number): string | undefined {
  const text = cleanMultiline(value);
  if ([...text].length > max) return `Use at most ${max} characters.`;
  if (EXPENSE_CONTROL.test(text.replace(/\n/g, ""))) return "Remove hidden or control characters.";
  return undefined;
}
