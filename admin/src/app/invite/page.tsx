import type { Metadata } from "next";

import { WorkspaceInvite } from "./workspace-invite";

export const metadata: Metadata = { title: "Workspace invitation · QRZA Admin" };

export default function WorkspaceInvitePage() {
  return (
    <main className="narrow">
      <h1>Workspace invitation</h1>
      <WorkspaceInvite />
    </main>
  );
}
