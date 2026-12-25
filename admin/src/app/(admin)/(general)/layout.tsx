import { Shell } from "../shell";

/** The pages outside any workspace: the workspaces themselves, notifications and the account. */
export default function GeneralLayout({ children }: { children: React.ReactNode }) {
  return <Shell>{children}</Shell>;
}
