"use client";

import { useState } from "react";

import { api } from "./api";
import type { CursorPage } from "./types";
import { type Load, useLoad } from "./use-load";

/** Pages loaded after `first`; dropped when the first page is read again. */
type More<T> = { first: CursorPage<T>; items: T[]; next: string | null; error: unknown };

export type CursorList<T> = {
  load: Load<CursorPage<T>>;
  reload: () => void;
  /** How many answers the first page has had (``useLoad``'s ``answers``). */
  answers: number;
  /** The first page's items and those of every page shown after it. */
  items: T[];
  /** The cursor of the page after the last one shown, or null at the end. */
  next: string | null;
  busy: boolean;
  /** Why the last Show more failed, if it did. */
  moreError: unknown;
  showMore: () => Promise<void>;
};

/**
 * A cursor-paged list at `path` (which may carry a query), first page first;
 * `showMore` adds the next page. A new path, key or reload starts again from
 * the first page.
 */
export function useCursorList<T>(path: string | null, refreshKey: unknown = null): CursorList<T> {
  const { load, reload, answers } = useLoad<CursorPage<T>>(path, refreshKey);
  const [more, setMore] = useState<More<T> | null>(null);
  const [busy, setBusy] = useState(false);
  const first = load.state === "ready" ? load.data : null;
  const extra = first !== null && more?.first === first ? more : null;
  const items = first ? [...first.data, ...(extra?.items ?? [])] : [];
  const next = first ? (extra ? extra.next : first.next_cursor) : null;

  async function showMore() {
    if (path === null || first === null || next === null) return;
    const kept = extra?.items ?? [];
    setBusy(true);
    try {
      const joiner = path.includes("?") ? "&" : "?";
      const page = await api<CursorPage<T>>(`${path}${joiner}cursor=${encodeURIComponent(next)}`);
      setMore({ first, items: [...kept, ...page.data], next: page.next_cursor, error: null });
    } catch (error) {
      setMore({ first, items: kept, next, error });
    } finally {
      setBusy(false);
    }
  }

  return { load, reload, answers, items, next, busy, moreError: extra?.error ?? null, showMore };
}
