/**
 * Leaves the signed-in area for a page outside it (sign-in), loading that page
 * afresh. A client-side navigation keeps earlier pages mounted out of sight with
 * their state, so the next sign-in in the same tab would meet a form still busy
 * with the last one, and whoever signs in next would get the last user's pages.
 */
export function leaveTo(path: string): void {
  window.location.replace(path);
}
