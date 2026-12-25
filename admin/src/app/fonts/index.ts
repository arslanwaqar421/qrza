import localFont from "next/font/local";

/*
 * Figtree for text and Gabarito for headings and totals, served from this site:
 * the Content-Security-Policy allows fonts from nowhere else. Each comes in two
 * files; the browser fetches the "ext" one only for the letters it adds (unicode-range).
 * Next.js reads these calls at build time, so their values must be written out.
 */

const text = localFont({ src: "./figtree-latin-wght-normal.woff2", weight: "300 900", variable: "--font-text" });
const heading = localFont({ src: "./gabarito-latin-wght-normal.woff2", weight: "400 900", variable: "--font-heading" });
const textExt = localFont({
  src: "./figtree-latin-ext-wght-normal.woff2",
  weight: "300 900",
  variable: "--font-text-ext",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+100-130, U+132-151, U+154-237, U+1E80-1EF3, U+20B9" }],
});
const headingExt = localFont({
  src: "./gabarito-latin-ext-wght-normal.woff2",
  weight: "400 900",
  variable: "--font-heading-ext",
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: "unicode-range", value: "U+100-130, U+132-151, U+154-237, U+1E80-1EF3, U+20B9" }],
});

export const fontVariables = `${text.variable} ${heading.variable} ${textExt.variable} ${headingExt.variable}`;
