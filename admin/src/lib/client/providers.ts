/** Banks and wallets with a logo in public/providers (see SOURCES.md there). */
const LOGOS: ReadonlySet<string> = new Set([
  "abl",
  "alfalah",
  "askari",
  "bankislami",
  "easypaisa",
  "faysal",
  "hbl",
  "hmb",
  "jazzcash",
  "mcb",
  "meezan",
  "scb",
  "silk",
  "soneri",
  "ubl",
]);

/** What the others are commonly called, short enough for the logo's place. */
const SHORT_NAMES: Readonly<Record<string, string>> = {
  bahl: "BAHL",
  dib: "DIB",
  js: "JS",
  nayapay: "NayaPay",
  nbp: "NBP",
  sadapay: "SadaPay",
};

export function providerLogo(code: string): string | null {
  return LOGOS.has(code) ? `/providers/${code}.png` : null;
}

/** The text in place of a logo: the usual short name, or the name's first letters. */
export function providerShortName(provider: { code: string; name: string }): string {
  return (
    SHORT_NAMES[provider.code] ??
    provider.name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 4)
      .map((word) => [...word][0].toUpperCase())
      .join("")
  );
}
