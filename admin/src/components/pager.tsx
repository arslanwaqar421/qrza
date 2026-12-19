"use client";

import { AUDIT_PAGE_SIZE } from "@/lib/client/audit";

/** Newer / Older buttons for an offset-paged list, newest first. */
export function Pager({
  offset,
  nextOffset,
  onChange,
  pageSize = AUDIT_PAGE_SIZE,
}: {
  offset: number;
  pageSize?: number;
  nextOffset: number | null;
  onChange: (offset: number) => void;
}) {
  if (offset === 0 && nextOffset === null) return null;
  return (
    <div className="row">
      <button
        type="button"
        className="secondary"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - pageSize))}
      >
        Newer
      </button>
      <button
        type="button"
        className="secondary"
        disabled={nextOffset === null}
        onClick={() => nextOffset !== null && onChange(nextOffset)}
      >
        Older
      </button>
    </div>
  );
}
