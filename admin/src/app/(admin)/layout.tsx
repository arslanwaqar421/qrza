import { SessionGate } from "@/lib/client/session";

import { AppHeader } from "./app-header";

export default function AdminLayout({ children }: LayoutProps<"/">) {
  return (
    <SessionGate>
      <AppHeader />
      <main>{children}</main>
    </SessionGate>
  );
}
