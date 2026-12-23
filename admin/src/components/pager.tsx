"use client";

import { useState } from "react";

import { AUDIT_PAGE_SIZE } from "@/lib/client/audit";

/** Where a Newer / Older list is: the cursors of the pages shown so far, the current one last. */
export type PageTrail = {
  /** The cursor of the page to show, or null for the newest. */
  cursor: string | null;
  older: (next: string) => void;
  newer: () => void;
  reset: () => void;
};

export function usePageTrail(): PageTrail {
  const [trail, setTrail] = useState<string[]>([]);
  return {
    cursor: trail.at(-1) ?? null,
    older: (next) => setTrail((t) => [...t, next]),
    newer: () => setTrail((t) => t.slice(0, -1)),
    reset: () => setTrail([]),
  };
}

/** Newer / Older buttons for a cursor-paged list, newest first. */
export function Pager({ trail, next }: { trail: PageTrail; next: string | null }) {
  if (trail.cursor === null && next === null) return null;
  return (
    <div className="row">
      <button type="button" className="secondary" disabled={trail.cursor === null} onClick={trail.newer}>
        Newer
      </button>
      <button
        type="button"
        className="secondary"
        disabled={next === null}
        onClick={() => next !== null && trail.older(next)}
      >
        Older
      </button>
    </div>
  );
}

/** Newer / Older buttons for an offset-paged list, newest first. */
export function OffsetPager({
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
