export type Theme = "light" | "dark";

/** Holds the light or dark choice; without it the site follows the system. Not a secret. */
export const THEME_COOKIE = "qrza-theme";

export function parseTheme(value: string | undefined): Theme | undefined {
  return value === "light" || value === "dark" ? value : undefined;
}
