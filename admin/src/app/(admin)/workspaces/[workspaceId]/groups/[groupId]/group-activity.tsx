"use client";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { isOversightOff, OversightOff } from "@/components/oversight-off";
import { Pager, usePageTrail } from "@/components/pager";
import { Picture } from "@/components/picture";
import { When } from "@/components/when";
import { actorName, AUDIT_PAGE_SIZE } from "@/lib/client/audit";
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
      <h2>Activity</h2>
      {load.state === "loading" && <Loading />}
      {load.state === "failed" &&
        (isOversightOff(load.error) ? <OversightOff workspace={workspace} /> : <ErrorText error={load.error} />)}
      {load.state === "ready" &&
        (load.data.data.length === 0 ? (
          <p className="muted">{trail.cursor === null ? "Nothing has happened in this group yet." : "No older activity."}</p>
        ) : (
          <ol className="list">
            {load.data.data.map((item) => (
              <li key={item.id} className="line">
                <Picture name={actorName(item)} id={null} kind="person" size={2.4} />
                <span className="grow">
                  <span>{item.summary}</span>
                  <span className="sub">
                    {actorName(item)}, <When at={item.created_at} />
                  </span>
                </span>
              </li>
            ))}
          </ol>
        ))}
      <Pager trail={trail} next={load.state === "ready" ? load.data.next_cursor : null} />
    </section>
  );
}
