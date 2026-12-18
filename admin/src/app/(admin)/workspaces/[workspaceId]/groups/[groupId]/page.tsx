import { Suspense } from "react";

import { GroupView } from "./group-view";

export default function GroupPage() {
  return (
    <Suspense fallback={<p className="muted">Loading…</p>}>
      <GroupView />
    </Suspense>
  );
}
