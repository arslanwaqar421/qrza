/**
 * Links QRZA mails open in the app: verify an email, reset a password, answer
 * a group invitation. The API builds them as {base}/verify-email#token=...,
 * {base}/reset-password#token=... and {base}/group-invite#token=...; a shared
 * workspace invitation is {base}/invite#token=... (the apps build it). The app
 * also takes the same paths on its own scheme (qrza://verify-email#token=...).
 *
 * The token travels in the fragment, so it never reaches a web server or a
 * Referer header. Here it is taken out of the link so it never becomes part of
 * a route, a URL the router keeps, or anything written to disk. Nothing here
 * logs: a token in a log could be used by whoever reads it.
 */

export type LinkKind = "verify-email" | "reset-password" | "group-invite" | "invite";

export const LINK_KINDS: readonly LinkKind[] = ["verify-email", "reset-password", "group-invite", "invite"];

/** Links that are invitations: answering one may need signing in first. */
export type InviteKind = Extract<LinkKind, "group-invite" | "invite">;

export type AccountLink = {
  kind: LinkKind;
  /** The route to open, without the token. */
  path: `/${LinkKind}`;
  /** null when the link carried no usable token. */
  token: string | null;
};

/**
 * The API's tokens are URL-safe base64 text: 20 to 128 characters for email
 * and password links, 43 for group and workspace invitations. Anything else is not a token
 * the API ever issued, so it is not sent.
 */
const TOKEN = /^[A-Za-z0-9_-]{20,128}$/;

const SCHEME = /^([A-Za-z][A-Za-z0-9+.-]*):\/\/([^/?#]*)(.*)$/;

/** The path part of a link, without its scheme, host, query or fragment. */
function pathOf(raw: string): { path: string; fragment: string; web: boolean } {
  let rest = raw.trim();
  const hashAt = rest.indexOf("#");
  const fragment = hashAt >= 0 ? rest.slice(hashAt + 1) : "";
  if (hashAt >= 0) rest = rest.slice(0, hashAt);
  const queryAt = rest.indexOf("?");
  if (queryAt >= 0) rest = rest.slice(0, queryAt);

  let web = false;
  const match = SCHEME.exec(rest);
  if (match) {
    const scheme = match[1].toLowerCase();
    const host = match[2];
    const after = match[3];
    if (scheme === "http" || scheme === "https") {
      rest = after;
      web = true;
    } else if (scheme === "exp" || scheme === "exps") {
      // Expo Go during development: exp://host:port/--/verify-email
      const marker = after.indexOf("/--/");
      rest = marker >= 0 ? after.slice(marker + 3) : after;
    } else {
      // The app's own scheme: qrza://verify-email (the "host" is the first segment).
      rest = `/${host}${after}`;
    }
  }
  return { path: rest, fragment, web };
}

/** The token in a fragment such as "token=abc", or null. */
function tokenFrom(fragment: string): string | null {
  let found: string | null = null;
  for (const part of fragment.split("&")) {
    const equals = part.indexOf("=");
    if (equals < 0 || part.slice(0, equals) !== "token") continue;
    // A link with two tokens is not one the API built.
    if (found !== null) return null;
    let value: string;
    try {
      value = decodeURIComponent(part.slice(equals + 1).replace(/\+/g, " "));
    } catch {
      return null;
    }
    found = value;
  }
  return found !== null && TOKEN.test(found) ? found : null;
}

/** The account link in `raw`, or null when it is any other link. Never throws. */
export function parseAccountLink(raw: string): AccountLink | null {
  if (typeof raw !== "string" || raw.length > 4096) return null;
  const parts = pathOf(raw);
  const segments = parts.path.split("/").filter(Boolean);
  // A web link may sit under a base path (https://example.com/app/verify-email);
  // inside the app the path is the link's name alone.
  if (segments.length === 0 || (!parts.web && segments.length !== 1)) return null;
  const last = segments[segments.length - 1];
  const kind = LINK_KINDS.find((item) => item === last);
  if (!kind) return null;
  return { kind, path: `/${kind}`, token: tokenFrom(parts.fragment) };
}
