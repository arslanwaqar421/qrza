import Link from "next/link";

import { ApiError } from "@/lib/client/api";
import { canSwitchOversight } from "@/lib/client/permissions";
import type { Workspace } from "@/lib/client/types";

/** True for the API's refusal of a read with ?oversight=true while oversight is off. */
export function isOversightOff(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && error.code === "oversight_disabled";
}

/**
 * Why a group read through oversight was refused, and who can change that,
 * instead of a generic error.
 */
export function OversightOff({ workspace }: { workspace: Workspace }) {
  return (
    <section role="alert" className="stack card" aria-label="Oversight is off">
      <h2>Oversight is off</h2>
      <p>
        The workspace Owner hasn&apos;t turned oversight on, so Owners and Admins can only open the groups they take
        part in.
      </p>
      {canSwitchOversight(workspace) ? (
        <p>
          <Link href={`/workspaces/${workspace.id}/settings`}>Turn oversight on in Settings</Link>
        </p>
      ) : (
        <p className="muted">Only the workspace Owner can turn it on.</p>
      )}
    </section>
  );
}
