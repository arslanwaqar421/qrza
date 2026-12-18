import { session } from "../auth/session";

export type Page<T> = { items: T[]; next_offset: number | null };

/** The API's largest page. */
const PAGE_LIMIT = 200;
/** A guard against a server that never stops paging. */
const MAX_PAGES = 10;

/** Every item of a paged list endpoint, as the signed-in user. */
export async function allPages<T>(path: string, signal?: AbortSignal): Promise<T[]> {
  const items: T[] = [];
  let offset: number | null = 0;
  for (let pages = 0; offset !== null && pages < MAX_PAGES; pages += 1) {
    const page: Page<T> = await session.authorized<Page<T>>(path, {
      query: offset ? { limit: PAGE_LIMIT, offset } : { limit: PAGE_LIMIT },
      signal,
    });
    items.push(...page.items);
    offset = page.next_offset;
  }
  return items;
}
