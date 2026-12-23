"use client";

import { api, TooManyItemsError } from "./api";
import type { CursorPage } from "./types";
import { type Load, useRead } from "./use-load";

/** The API's largest page (`CURSOR_PAGE_MAX`). */
const PAGE_LIMIT = 100;
/** A guard against a list that never ends: 2,000 items at most. */
const MAX_PAGES = 20;

/**
 * Every item of the cursor-paged list at `path` (which may carry a query),
 * PAGE_LIMIT at a time. Throws TooManyItemsError when there are more than
 * MAX_PAGES pages, rather than returning a list cut short.
 */
export async function allPages<T>(path: string): Promise<T[]> {
  const first = `${path}${path.includes("?") ? "&" : "?"}limit=${PAGE_LIMIT}`;
  const items: T[] = [];
  let cursor: string | null = null;
  let pages = 0;
  do {
    const page: CursorPage<T> = await api<CursorPage<T>>(
      cursor === null ? first : `${first}&cursor=${encodeURIComponent(cursor)}`,
    );
    items.push(...page.data);
    cursor = page.next_cursor;
    pages += 1;
  } while (cursor !== null && pages < MAX_PAGES);
  if (cursor !== null) throw new TooManyItemsError();
  return items;
}

/** ``useLoad`` of every item of a cursor-paged list (``allPages``), for pickers and name maps. */
export function useAllPages<T>(
  path: string | null,
  refreshKey: unknown = null,
): { load: Load<T[]>; reload: () => void; answers: number } {
  return useRead<T[]>(path, refreshKey, allPages as (path: string) => Promise<T[]>);
}
