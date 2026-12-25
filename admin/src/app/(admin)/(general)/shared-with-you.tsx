"use client";

import Link from "next/link";

import { ErrorText } from "@/components/error-text";
import { Icon } from "@/components/icon";
import { Picture } from "@/components/picture";
import { ShowMore } from "@/components/show-more";
import { formatAmount } from "@/lib/client/money";
import { SHARED_GROUPS } from "@/lib/client/shared-groups";
import type { SharedGroup } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";

function standing(group: SharedGroup): string {
  const net = formatAmount(group.net);
  if (net === null) return "Balance unavailable";
  if (net.sign === 0) return "Settled up";
  return `${net.sign > 0 ? "You get back" : "You owe"} ${group.currency} ${net.text}`;
}

/** Links to groups shared with the current user: who shared each, and where they stand in it. */
export function SharedGroupLinks({ groups }: { groups: SharedGroup[] }) {
  return (
    <ul className="list">
      {groups.map((group) => {
        const archived = group.group_status === "archived" || group.workspace_status === "archived";
        return (
          <li key={group.group_id} className="line">
            <Picture name={group.group_name} id={null} kind="group" size={2.6} />
            <span className="grow">
              <Link
                className="title cover"
                href={`/workspaces/${group.workspace_id}/groups/${group.group_id}`}
              >
                {group.group_name}
              </Link>
              <span className="sub">
                {`Shared by ${group.shared_by} · ${standing(group)}${archived ? " · archived" : ""}`}
              </span>
            </span>
            <Icon name="next" size={20} />
          </li>
        );
      })}
    </ul>
  );
}

/**
 * Groups the current user was invited to without joining the workspace. Most people
 * have none, so nothing shows until there is one, or until reading them failed.
 */
export function SharedWithYou() {
  const list = useCursorList<SharedGroup>(`${SHARED_GROUPS}?limit=100`);
  const { load, items } = list;
  if (load.state !== "failed" && items.length === 0) return null;
  return (
    <section className="stack">
      <h2>Shared with you</h2>
      {load.state === "failed" ? <ErrorText error={load.error} /> : <SharedGroupLinks groups={items} />}
      <ShowMore list={list} />
    </section>
  );
}
