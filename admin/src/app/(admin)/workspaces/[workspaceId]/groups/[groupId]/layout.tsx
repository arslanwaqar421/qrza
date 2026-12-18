import { Suspense, type ReactNode } from "react";

import { GroupShell } from "./group-view";

export default function GroupLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={<p className="muted">Loading…</p>}>
      <GroupShell>{children}</GroupShell>
    </Suspense>
  );
}
