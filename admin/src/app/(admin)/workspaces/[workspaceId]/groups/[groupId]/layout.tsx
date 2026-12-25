import { Suspense, type ReactNode } from "react";

import { PageLoading } from "@/components/loading";

import { GroupShell } from "./group-view";

export default function GroupLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={<PageLoading />}>
      <GroupShell>{children}</GroupShell>
    </Suspense>
  );
}
