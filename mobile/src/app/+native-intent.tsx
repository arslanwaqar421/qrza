import { parseAccountLink } from "../links/accountLinks";
import { pendingLinks } from "../links/pendingLinks";

/**
 * Every link the system opens the app with passes through here first. An
 * account link's token is moved to memory and the app opens the link's screen
 * by its bare path, so the token never becomes part of a route. Any other link
 * goes on unchanged. This must never throw.
 */
export function redirectSystemPath({ path }: { path: string; initial: boolean }): string {
  try {
    const link = parseAccountLink(path);
    if (!link) return path;
    pendingLinks.hold(link.kind, link.token);
    return link.path;
  } catch {
    return "/";
  }
}
