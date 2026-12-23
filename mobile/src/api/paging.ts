import { session } from "../auth/session";
import { TooManyItemsError } from "./errors";

export type Page<T> = { items: T[]; next_offset: number | null };
/** A cursor-paged list (API spec 1.3): pass `next_cursor` back as `cursor` for the next page. */
export type CursorPage<T> = { data: T[]; next_cursor: string | null };

/** The API's largest offset page. */
const PAGE_LIMIT = 200;
/** The API's largest cursor page (`CURSOR_PAGE_MAX`). */
const CURSOR_PAGE_LIMIT = 100;
/** A guard against a server that never stops paging. */
const MAX_PAGES = 10;
/** The same guard for cursor pages: as many items as MAX_PAGES offset pages. */
const MAX_CURSOR_PAGES = 20;

function sentFilters(filters: Record<string, string | undefined>): Record<string, string> {
  const sent: Record<string, string> = {};
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined) sent[key] = value;
  }
  return sent;
}

/**
 * Every item of a cursor-paged list endpoint, as the signed-in user, with any
 * filters the endpoint takes (an undefined filter is not sent). Throws
 * TooManyItemsError when there are more than MAX_CURSOR_PAGES pages, rather
 * than returning a list cut short.
 */
export async function allPages<T>(
  path: string,
  signal?: AbortSignal,
  filters: Record<string, string | undefined> = {},
): Promise<T[]> {
  const sent = sentFilters(filters);
  const items: T[] = [];
  let cursor: string | null = null;
  let pages = 0;
  do {
    const page: CursorPage<T> = await session.authorized<CursorPage<T>>(path, {
      query: cursor
        ? { ...sent, limit: CURSOR_PAGE_LIMIT, cursor }
        : { ...sent, limit: CURSOR_PAGE_LIMIT },
      signal,
    });
    items.push(...page.data);
    cursor = page.next_cursor;
    pages += 1;
  } while (cursor !== null && pages < MAX_CURSOR_PAGES);
  if (cursor !== null) throw new TooManyItemsError();
  return items;
}

/** `allPages` for a list still paged by offset. */
export async function allOffsetPages<T>(
  path: string,
  signal?: AbortSignal,
  filters: Record<string, string | undefined> = {},
): Promise<T[]> {
  const sent = sentFilters(filters);
  const items: T[] = [];
  let offset: number | null = 0;
  for (let pages = 0; offset !== null && pages < MAX_PAGES; pages += 1) {
    const page: Page<T> = await session.authorized<Page<T>>(path, {
      query: offset ? { ...sent, limit: PAGE_LIMIT, offset } : { ...sent, limit: PAGE_LIMIT },
      signal,
    });
    items.push(...page.items);
    offset = page.next_offset;
  }
  if (offset !== null) throw new TooManyItemsError();
  return items;
}
