"use client";

import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { isOversightOff, OversightOff } from "@/components/oversight-off";
import { Pager } from "@/components/pager";
import { actorName, AUDIT_PAGE_SIZE, localDateTime } from "@/lib/client/audit";
import { useGroup } from "@/lib/client/group";
import type { ActivityItem, Page } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { useWorkspace } from "@/lib/client/workspace";

/** The group's timeline, newest first: expenses, edits, payments, people, settings and oversight reads. */
export function GroupActivity() {
  const { workspace } = useWorkspace();
  const { group, readQuery } = useGroup();
  const [offset, setOffset] = useState(0);
  const query = new URLSearchParams(readQuery);
  query.set("limit", String(AUDIT_PAGE_SIZE));
  query.set("offset", String(offset));
  const { load } = useLoad<Page<ActivityItem>>(`/workspaces/${workspace.id}/groups/${group.id}/activity?${query}`);

  return (
    <section className="stack" aria-label="Group activity">
      <h3>Activity</h3>
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" &&
        (isOversightOff(load.error) ? <OversightOff workspace={workspace} /> : <ErrorText error={load.error} />)}
      {load.state === "ready" &&
        (load.data.items.length === 0 ? (
          <p className="muted">{offset === 0 ? "Nothing has happened in this group yet." : "No older activity."}</p>
        ) : (
          <ol className="list">
            {load.data.items.map((item) => (
              <li key={item.id}>
                <span>{item.summary}</span>{" "}
                <span className="muted">
                  {actorName(item)} · <time dateTime={item.created_at}>{localDateTime(item.created_at)}</time>
                </span>
              </li>
            ))}
          </ol>
        ))}
      <Pager
        offset={offset}
        nextOffset={load.state === "ready" ? load.data.next_offset : null}
        onChange={setOffset}
      />
    </section>
  );
}
