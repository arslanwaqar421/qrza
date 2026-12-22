import { VerifyEmailBanner } from "@/components/verify-email-banner";
import { UnreadProvider } from "@/lib/client/notifications";
import { SessionGate } from "@/lib/client/session";

import { AppHeader } from "./app-header";

export default function AdminLayout({ children }: LayoutProps<"/">) {
  return (
    <SessionGate>
      <UnreadProvider>
        <AppHeader />
        <main>
          <VerifyEmailBanner />
          {children}
        </main>
      </UnreadProvider>
    </SessionGate>
  );
}
