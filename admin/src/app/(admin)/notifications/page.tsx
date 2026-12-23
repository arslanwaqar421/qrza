"use client";

import Link from "next/link";
import { useState } from "react";

import { ErrorText } from "@/components/error-text";
import { OffsetPager } from "@/components/pager";
import { api } from "@/lib/client/api";
import { localDateTime } from "@/lib/client/audit";
import {
  type AppNotification,
  NOTIFICATION_PAGE_SIZE,
  notificationHref,
  unreadText,
  useUnread,
} from "@/lib/client/notifications";
import type { Page } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";

function markRead(id: string): Promise<void> {
  return api<void>(`/me/notifications/${id}/read`, { method: "POST" });
}

/** The signed-in user's notifications across workspaces, newest first. */
export default function NotificationsPage() {
  const unread = useUnread();
  const [offset, setOffset] = useState(0);
  const { load, reload } = useLoad<Page<AppNotification>>(
    `/me/notifications?limit=${NOTIFICATION_PAGE_SIZE}&offset=${offset}`,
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
    (load.state === "ready" && load.data.items.some(isUnread));

  return (
    <section className="stack">
      <p>
        <Link href="/">All workspaces</Link>
      </p>
      <h1>Notifications</h1>
      {anyUnread && (
        <div className="row">
          <button type="button" className="secondary" onClick={() => void readAll()} disabled={busy}>
            Mark all as read
          </button>
        </div>
      )}
      {error !== null && <ErrorText error={error} />}
      {load.state === "loading" && <p className="muted">Loading…</p>}
      {load.state === "failed" && <ErrorText error={load.error} />}
      {load.state === "ready" &&
        (load.data.items.length === 0 ? (
          <p className="muted">{offset === 0 ? "No notifications yet." : "No older notifications."}</p>
        ) : (
          <ol className="list" aria-label="Notifications">
            {load.data.items.map((item) => {
              const href = notificationHref(item);
              const isNew = isUnread(item);
              return (
                <li key={item.id} className="stack">
                  <span>
                    {isNew && <strong>New · </strong>}
                    {href ? (
                      <Link href={href} onClick={() => opened(item)}>
                        {item.title}
                      </Link>
                    ) : (
                      item.title
                    )}
                  </span>
                  <span>{item.body}</span>
                  <span className="muted">
                    <time dateTime={item.created_at}>{localDateTime(item.created_at)}</time>
                  </span>
                  {isNew && (
                    <div className="row">
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => void readOne(item.id)}
                        disabled={busy}
                        aria-label={`Mark "${item.title}" as read`}
                      >
                        Mark as read
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        ))}
      <OffsetPager
        offset={offset}
        pageSize={NOTIFICATION_PAGE_SIZE}
        nextOffset={load.state === "ready" ? load.data.next_offset : null}
        onChange={setOffset}
      />
    </section>
  );
}
