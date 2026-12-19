/**
 * Mailed links carry their token in the URL fragment (#token=...), which the
 * browser never sends to a server or puts in a Referer header.
 */

/** Tokens are base64url; anything else is not a token. */
const TOKEN = /^[A-Za-z0-9_-]{1,512}$/;

/**
 * The token in this page's fragment, or null. The fragment is removed from the
 * address bar and the history entry straight away, so it is not left behind in
 * the history, a bookmark or a shared screen.
 */
export function takeFragmentToken(): string | null {
  const { hash, pathname, search } = window.location;
  if (!hash) return null;
  window.history.replaceState(null, "", pathname + search);
  const token = new URLSearchParams(hash.slice(1)).get("token");
  return token !== null && TOKEN.test(token) ? token : null;
}
