"use client";

import { ErrorText } from "@/components/error-text";
import { isOversightOff, OversightOff } from "@/components/oversight-off";
import { Pager, usePageTrail } from "@/components/pager";
import { actorName, AUDIT_PAGE_SIZE, localDateTime } from "@/lib/client/audit";
import { useGroup } from "@/lib/client/group";
import type { ActivityItem, CursorPage } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/** The group's timeline, newest first: expenses, edits, payments, people, settings and oversight reads. */
export function GroupActivity() {
  const { workspace } = useWorkspace();
  const { group, readQuery } = useGroup();
  const trail = usePageTrail();
  const query = new URLSearchParams(readQuery);
  query.set("limit", String(AUDIT_PAGE_SIZE));
  if (trail.cursor !== null) query.set("cursor", trail.cursor);
  const { load } = useLoad<CursorPage<ActivityItem>>(`/workspaces/${workspace.id}/groups/${group.id}/activity?${query}`);

  return (
    <section className="stack" aria-label="Group activity">
      <h3>Activity</h3>
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" &&
        (isOversightOff(load.error) ? <OversightOff workspace={workspace} /> : <ErrorText error={load.error} />)}
      {load.state === "ready" &&
        (load.data.data.length === 0 ? (
          <p className="muted">{trail.cursor === null ? "Nothing has happened in this group yet." : "No older activity."}</p>
        ) : (
          <ol className="list">
            {load.data.data.map((item) => (
              <li key={item.id}>
                <span>{item.summary}</span>{" "}
                <span className="muted">
                  {actorName(item)} · <time dateTime={item.created_at}>{localDateTime(item.created_at)}</time>
                </span>
              </li>
            ))}
          </ol>
        ))}
      <Pager trail={trail} next={load.state === "ready" ? load.data.next_cursor : null} />
    </section>
  );
}
