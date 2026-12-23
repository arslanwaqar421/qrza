import { session } from "../auth/session";
import { TooManyItemsError } from "./errors";

/** A cursor-paged list (API spec 1.3): pass `next_cursor` back as `cursor` for the next page. */
export type CursorPage<T> = { data: T[]; next_cursor: string | null };

/** The API's largest page (`CURSOR_PAGE_MAX`). */
const PAGE_LIMIT = 100;
/** A guard against a server that never stops paging: 2,000 items at most. */
const MAX_PAGES = 20;

/**
 * Every item of a cursor-paged list endpoint, as the signed-in user, with any
 * filters the endpoint takes (an undefined filter is not sent). Throws
 * TooManyItemsError when there are more than MAX_PAGES pages, rather
 * than returning a list cut short.
 */
export async function allPages<T>(
  path: string,
  signal?: AbortSignal,
  filters: Record<string, string | undefined> = {},
): Promise<T[]> {
  const sent: Record<string, string> = {};
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined) sent[key] = value;
  }
  const items: T[] = [];
  let cursor: string | null = null;
  let pages = 0;
  do {
    const page: CursorPage<T> = await session.authorized<CursorPage<T>>(path, {
      query: cursor
        ? { ...sent, limit: PAGE_LIMIT, cursor }
        : { ...sent, limit: PAGE_LIMIT },
      signal,
    });
    items.push(...page.data);
    cursor = page.next_cursor;
    pages += 1;
  } while (cursor !== null && pages < MAX_PAGES);
  if (cursor !== null) throw new TooManyItemsError();
  return items;
}
