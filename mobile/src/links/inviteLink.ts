/**
 * The link a shared workspace invitation carries: https://<host>/invite#token=...
 * on the host QRZA mails link to (the build's QRZA_APP_LINK_HOST). The admin web
 * answers it in a browser, and the app opens it where app links are set up. The
 * token is in the fragment, which is never sent to a web server.
 */

import Constants from "expo-constants";

const HOST = /^[a-z0-9.-]{1,253}$/;

/** The invitation link for `token`, or null when this build has no link host. */
export function invitationLink(token: string): string | null {
  const extra = Constants.expoConfig?.extra as { appLinkHost?: unknown } | undefined;
  const host = extra?.appLinkHost;
  if (typeof host !== "string" || !HOST.test(host)) return null;
  return `https://${host}/invite#token=${encodeURIComponent(token)}`;
}
