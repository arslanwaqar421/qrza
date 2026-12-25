/**
 * Checks run before a form is sent, mirroring the API's rules so people get
 * quick answers. The API checks everything again; these never replace it.
 */

export const PASSWORD_MIN = 10;
export const PASSWORD_MAX = 128;
export const DISPLAY_NAME_MAX = 60;
export const EMAIL_MAX = 254;
/** Longest password the sign-in field takes; the API decides what is right. */
export const SIGN_IN_PASSWORD_MAX = 512;

// One @, no spaces, a dotted domain: the same plain rule the API uses.
const EMAIL = /^[^@\s]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$/;
// Any Unicode "other" character (control, format such as ZWNJ or RLM, soft
// hyphen, private use, unassigned), which the API refuses in names and emails.
const HIDDEN = /\p{C}/u;

export function normaliseEmail(value: string): string {
  return value.trim().toLowerCase();
}

export function emailError(value: string): string | undefined {
  const email = normaliseEmail(value);
  if (!email) return "Enter your email.";
  if (email.length > EMAIL_MAX || !EMAIL.test(email) || HIDDEN.test(email)) {
    return "Enter a valid email, like name@example.com.";
  }
  return undefined;
}

/** An invitee's email: its own wording when missing, the rest is shared. */
export function inviteeEmailError(value: string): string | undefined {
  return value.trim() ? emailError(value) : "Enter their email address.";
}

export function newPasswordError(value: string): string | undefined {
  // The API counts characters after NFKC normalisation.
  const length = [...value.normalize("NFKC")].length;
  if (length < PASSWORD_MIN) return `Use at least ${PASSWORD_MIN} characters.`;
  if (length > PASSWORD_MAX) return `Use at most ${PASSWORD_MAX} characters.`;
  return undefined;
}

export function displayNameError(value: string): string | undefined {
  const name = value.trim();
  if (!name) return "Enter your name.";
  if ([...name].length > DISPLAY_NAME_MAX) return `Use at most ${DISPLAY_NAME_MAX} characters.`;
  if (HIDDEN.test(name)) return "Remove hidden or control characters.";
  return undefined;
}
