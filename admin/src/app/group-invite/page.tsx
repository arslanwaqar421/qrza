import type { Metadata } from "next";

import { GroupInvite } from "./group-invite";

export const metadata: Metadata = { title: "Group invitation · QRZA Admin" };

export default function GroupInvitePage() {
  return (
    <main className="narrow">
      <h1>Group invitation</h1>
      <GroupInvite />
    </main>
  );
}
