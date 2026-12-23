import { parseAccountLink } from "../links/accountLinks";
import { pendingLinks } from "../links/pendingLinks";

/**
 * Every link the system opens the app with passes through here first. An
 * account link's token is moved to memory and the app opens the link's screen
 * by its bare path, so the token never becomes part of a route. Any other link
 * goes on unchanged. This must never throw.
 */
export function redirectSystemPath({
  path,
}: {
  path: string;
  initial: boolean;
}): string {
  try {
    // Google's redirect back after sign-in (see auth/google): expo-auth-session
    // reads it, so its code never becomes a route.
    if (
      /^com\.googleusercontent\.apps\.[0-9a-z-]+:/i.test(path) ||
      /^\/?oauthredirect\b/i.test(path)
    ) {
      return "/sign-in";
    }
    const link = parseAccountLink(path);
    // A fragment carrying a token on any other link is dropped, so a token
    // never reaches the router whatever the link looks like.
    if (!link)
      return /#.*token=/i.test(path) ? path.slice(0, path.indexOf("#")) : path;
    pendingLinks.hold(link.kind, link.token);
    return link.path;
  } catch {
    return "/";
  }
}
