"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { PageHead } from "@/components/page-head";
import { Pager, usePageTrail } from "@/components/pager";
import { When } from "@/components/when";
import { api } from "@/lib/client/api";
import {
  type AppNotification,
  NOTIFICATION_PAGE_SIZE,
  notificationHref,
  unreadText,
  useUnread,
} from "@/lib/client/notifications";
import type { CursorPage } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";

function markRead(id: string): Promise<void> {
  return api<void>(`/me/notifications/${id}/read`, { method: "POST" });
}

/** The signed-in user's notifications across workspaces, newest first. */
export default function NotificationsPage() {
  const unread = useUnread();
  const trail = usePageTrail();
  const cursor = trail.cursor === null ? "" : `&cursor=${encodeURIComponent(trail.cursor)}`;
  const { load, reload } = useLoad<CursorPage<AppNotification>>(
    `/me/notifications?limit=${NOTIFICATION_PAGE_SIZE}${cursor}`,
  );
  // Marked read here since the page was read; the list itself is not re-read for one.
  const [readIds, setReadIds] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const isUnread = (item: AppNotification) => item.read_at === null && !readIds.has(item.id);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  function readOne(id: string) {
    return run(async () => {
      await markRead(id);
      setReadIds((current) => new Set(current).add(id));
      unread.reload();
    });
  }

  function readAll() {
    return run(async () => {
      await api<void>("/me/notifications/read-all", { method: "POST" });
      reload();
      unread.reload();
    });
  }

  /**
   * Opening an unread notification marks it read on the way; it shows as read
   * only once the API has said so (a new tab keeps this page open).
   */
  function opened(item: AppNotification) {
    if (!isUnread(item)) return;
    void markRead(item.id).then(
      () => {
        setReadIds((current) => new Set(current).add(item.id));
        unread.reload();
      },
      () => undefined,
    );
  }

  const anyUnread =
    unreadText(unread.load.state === "ready" ? unread.load.data : undefined) !== null ||
    (load.state === "ready" && load.data.data.some(isUnread));

  return (
    <section className="stack">
      <PageHead title="Notifications">
        {anyUnread && (
          <button type="button" className="secondary" onClick={() => void readAll()} disabled={busy}>
            Mark all as read
          </button>
        )}
      </PageHead>
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <Loading />}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.data.length === 0 ? (
          <p className="muted">{trail.cursor === null ? "No notifications yet." : "No older notifications."}</p>
        ) : (
          <ol className="list" aria-label="Notifications">
            {load.data.data.map((item) => {
              const href = notificationHref(item);
              const isNew = isUnread(item);
              return (
                <li key={item.id} className="line">
                  <span className={isNew ? "dot new" : "dot"} />
                  <span className="grow">
                    {isNew && <span className="sr-only">New: </span>}
                    {href ? (
                      <Link className="title cover" href={href} onClick={() => opened(item)}>
                        {item.title}
                      </Link>
                    ) : (
                      <span className="title">{item.title}</span>
                    )}
                    <span className="sub">{item.body}</span>
                    <span className="sub">
                      <When at={item.created_at} />
                    </span>
                  </span>
                  {isNew && (
                    <button
                      type="button"
                      className="link"
                      onClick={() => void readOne(item.id)}
                      disabled={busy}
                      aria-label={`Mark "${item.title}" as read`}
                    >
                      Mark as read
                    </button>
                  )}
                </li>
              );
            })}
          </ol>
        ))}
      <Pager trail={trail} next={load.state === "ready" ? load.data.next_cursor : null} />
    </section>
  );
}
