/**
 * The bytes of profile pictures, workspace logos and group images, as data URIs.
 * An id always names the same picture (a new one gets a new id), so each is
 * loaded once and kept in memory until the person signs out.
 */

import { session } from "../auth/session";
import { segment } from "./http";

/** At most 384 pixels square each, so this stays small. */
const KEPT = 200;

const pictures = new Map<string, Promise<string>>();
let clearedOnSignOut = false;

export function getPicture(id: string): Promise<string> {
  if (!clearedOnSignOut) {
    clearedOnSignOut = true;
    session.onSignOut(() => pictures.clear());
  }
  const known = pictures.get(id);
  if (known) return known;
  const loading = session.authorized<string>(`/pictures/${segment(id)}`, { image: true });
  pictures.set(id, loading);
  // A failure isn't kept, so the next screen tries again.
  loading.catch(() => {
    if (pictures.get(id) === loading) pictures.delete(id);
  });
  if (pictures.size > KEPT) pictures.delete(pictures.keys().next().value as string);
  return loading;
}
