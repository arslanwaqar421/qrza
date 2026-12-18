/**
 * Checks run before a form is sent, mirroring the API's rules so people get
 * quick answers. The API checks everything again; these never replace it.
 */

export const PASSWORD_MIN = 10;
export const PASSWORD_MAX = 128;
export const DISPLAY_NAME_MAX = 60;
export const EMAIL_MAX = 254;

// One @, no spaces, a dotted domain: the same plain rule the API uses.
const EMAIL = /^[^@\s]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$/;
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/;

export function normaliseEmail(value: string): string {
  return value.trim().toLowerCase();
}

export function emailError(value: string): string | undefined {
  const email = normaliseEmail(value);
  if (!email) return "Enter your email.";
  if (email.length > EMAIL_MAX || !EMAIL.test(email) || CONTROL.test(email)) {
    return "Enter a valid email, like name@example.com.";
  }
  return undefined;
}

export function newPasswordError(value: string): string | undefined {
  const length = [...value].length;
  if (length < PASSWORD_MIN) return `Use at least ${PASSWORD_MIN} characters.`;
  if (length > PASSWORD_MAX) return `Use at most ${PASSWORD_MAX} characters.`;
  return undefined;
}

export function displayNameError(value: string): string | undefined {
  const name = value.trim();
  if (!name) return "Enter your name.";
  if ([...name].length > DISPLAY_NAME_MAX) return `Use at most ${DISPLAY_NAME_MAX} characters.`;
  if (CONTROL.test(name)) return "Use letters, numbers and spaces.";
  return undefined;
}
