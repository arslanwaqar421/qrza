import { UnreadProvider } from "@/lib/client/notifications";
import { SessionGate } from "@/lib/client/session";

/** The side menu comes with each layout below: a workspace's differs from the rest. */
export default function AdminLayout({ children }: LayoutProps<"/">) {
  return (
    <SessionGate>
      <UnreadProvider>{children}</UnreadProvider>
    </SessionGate>
  );
}
