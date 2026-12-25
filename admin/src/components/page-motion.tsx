import { ViewTransition, type ReactNode } from "react";

/**
 * Fades one page into the next (globals.css, "Changing page"). Used by the
 * template.tsx files, which Next.js mounts afresh for each page under them.
 */
export function PageMotion({ children }: { children: ReactNode }) {
  return (
    <ViewTransition enter="page-in" exit="page-out" default="none">
      {/* One box, so the page moves as a whole. */}
      <div className="stack wide">{children}</div>
    </ViewTransition>
  );
}
