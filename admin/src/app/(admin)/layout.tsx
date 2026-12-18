import { VerifyEmailBanner } from "@/components/verify-email-banner";
import { SessionGate } from "@/lib/client/session";

import { AppHeader } from "./app-header";

export default function AdminLayout({ children }: LayoutProps<"/">) {
  return (
    <SessionGate>
      <AppHeader />
      <main>
        <VerifyEmailBanner />
        {children}
      </main>
    </SessionGate>
  );
}
