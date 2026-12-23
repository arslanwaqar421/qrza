"use client";

import { ErrorText } from "@/components/error-text";
import type { CursorList } from "@/lib/client/use-cursor-list";

/** The Show more button under a cursor-paged list, and why the last one failed. */
export function ShowMore<T>({ list }: { list: CursorList<T> }) {
  return (
    <>
      {list.moreError !== null && <ErrorText error={list.moreError} />}
      {list.next !== null && (
        <p>
          <button type="button" onClick={list.showMore} disabled={list.busy}>
            {list.busy ? "Loading…" : "Show more"}
          </button>
        </p>
      )}
    </>
  );
}
