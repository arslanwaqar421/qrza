"use client";

import { useState, type FormEvent } from "react";

import { ErrorText } from "@/components/error-text";
import { Loading } from "@/components/loading";
import { Picture } from "@/components/picture";
import { ShowMore } from "@/components/show-more";
import { api } from "@/lib/client/api";
import { localDateTime } from "@/lib/client/dates";
import { dialogs } from "@/lib/client/dialogs";
import { useGroup } from "@/lib/client/group";
import { canRecordExpense } from "@/lib/client/permissions";
import { useAccount } from "@/lib/client/session";
import type { Comment, Expense } from "@/lib/client/types";
import { useCursorList } from "@/lib/client/use-cursor-list";
import { useWorkspace } from "@/lib/client/workspace";

const BODY_MAX = 2000;

/** What this person may do in the thread. The API decides; these only hide controls. */
interface Rights {
  /** Post, reply, and edit their own. */
  write: boolean;
  /** Delete their own: still allowed on a reversed expense, and to a Viewer. */
  remove: boolean;
}

/**
 * The comment thread of an expense (API Specification 8.1). Bodies are only ever
 * rendered as text, and never logged.
 */
export function Comments({ expense }: { expense: Expense }) {
  const { workspace } = useWorkspace();
  const { group, oversight, readQuery } = useGroup();
  const base = `/workspaces/${workspace.id}`;
  const path = `${base}/expenses/${expense.id}/comments`;
  const list = useCursorList<Comment>(`${path}${readQuery}`);
  // Saved edits, shown over the list they were made on; a reload replaces them.
  const [edits, setEdits] = useState<{ answers: number; byId: Record<string, Comment> }>({ answers: 0, byId: {} });

  const items = list.items.map((item) => (edits.answers === list.answers ? (edits.byId[item.id] ?? item) : item));
  const loaded = new Set(items.map((item) => item.id));
  // A reply whose parent is on a page not shown yet stays in order at the top level.
  const nested = (item: Comment) => item.parent_id !== null && loaded.has(item.parent_id);

  const writable = !oversight && group.status === "active" && workspace.status === "active";
  const rights: Rights = {
    write: writable && expense.status === "active" && canRecordExpense(workspace),
    remove: writable,
  };

  function saved(comment: Comment) {
    setEdits((prev) => ({
      answers: list.answers,
      byId: { ...(prev.answers === list.answers ? prev.byId : {}), [comment.id]: comment },
    }));
  }

  async function post(body: string, parentId?: string) {
    await api<Comment>(path, { method: "POST", body: parentId ? { body, parent_id: parentId } : { body } });
    list.reload();
  }

  const row = (comment: Comment) => (
    <CommentItem
      comment={comment}
      base={base}
      rights={rights}
      onReply={(body) => post(body, comment.id)}
      onSaved={saved}
      onDeleted={list.reload}
    />
  );

  return (
    <section className="stack" aria-label="Comments">
      <h2>Comments</h2>
      {list.load.state === "loading" && <Loading />}
      {list.load.state === "failed" && <ErrorText error={list.load.error} />}
      {list.load.state === "ready" && items.length === 0 && <p className="muted">No comments yet.</p>}
      {items.length > 0 && (
        <ul className="list">
          {items
            .filter((item) => !nested(item))
            .map((item) => {
              const replies = items.filter((reply) => nested(reply) && reply.parent_id === item.id);
              return (
                <li key={item.id} className="stack">
                  {row(item)}
                  {replies.length > 0 && (
                    <ul className="list replies">
                      {replies.map((reply) => (
                        <li key={reply.id}>{row(reply)}</li>
                      ))}
                    </ul>
                  )}
                </li>
              );
            })}
        </ul>
      )}
      <ShowMore list={list} />
      {rights.write && <CommentForm label="Add a comment" submit="Post comment" onSubmit={(body) => post(body)} />}
    </section>
  );
}

function CommentItem({
  comment,
  base,
  rights,
  onReply,
  onSaved,
  onDeleted,
}: {
  comment: Comment;
  base: string;
  rights: Rights;
  onReply: (body: string) => Promise<void>;
  onSaved: (comment: Comment) => void;
  onDeleted: () => void;
}) {
  const account = useAccount();
  const [open, setOpen] = useState<"reply" | "edit" | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (comment.deleted) return <p className="muted">Comment deleted</p>;

  const mine = comment.author?.id === account.id;
  const author = comment.author?.display_name ?? "Unknown";
  const canReply = rights.write && comment.parent_id === null;
  const canEdit = rights.write && mine;
  const canDelete = rights.remove && mine;

  async function save(body: string) {
    onSaved(await api<Comment>(`${base}/comments/${comment.id}`, { method: "PATCH", body: { body } }));
    setOpen(null);
  }

  async function reply(body: string) {
    await onReply(body);
    setOpen(null);
  }

  async function remove() {
    const sure = await dialogs.confirm({
      title: "Delete this comment?",
      text: "This can't be undone.",
      action: "Delete",
      stop: true,
    });
    if (!sure) return;
    setBusy(true);
    setError(null);
    try {
      await api<void>(`${base}/comments/${comment.id}`, { method: "DELETE" });
      onDeleted();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="stack">
      <p className="named">
        <Picture name={comment.author?.display_name} id={comment.author?.avatar_id} kind="person" />
        <strong>{author}</strong>
        <span className="muted">
          {localDateTime(comment.created_at)}
          {comment.edited_at && " (edited)"}
        </span>
      </p>
      {open === "edit" && canEdit ? (
        <CommentForm
          label="Edit comment"
          submit="Save"
          initial={comment.body ?? ""}
          onSubmit={save}
          onCancel={() => setOpen(null)}
        />
      ) : (
        <p className="comment-body">{comment.body}</p>
      )}
      {open === null && (canReply || canEdit || canDelete) && (
        <div className="row">
          {canReply && (
            <button type="button" className="link" onClick={() => setOpen("reply")}>
              Reply
            </button>
          )}
          {canEdit && (
            <button type="button" className="link" onClick={() => setOpen("edit")}>
              Edit
            </button>
          )}
          {canDelete && (
            <button type="button" className="link" onClick={remove} disabled={busy}>
              Delete
            </button>
          )}
        </div>
      )}
      {error !== null && <ErrorText error={error} />}
      {open === "reply" && canReply && (
        <CommentForm
          label={`Reply to ${author}`}
          submit="Post reply"
          onSubmit={reply}
          onCancel={() => setOpen(null)}
        />
      )}
    </article>
  );
}

/** A comment's text box. What was typed stays when the API refuses it. */
function CommentForm({
  label,
  submit,
  initial = "",
  onSubmit,
  onCancel,
}: {
  label: string;
  submit: string;
  initial?: string;
  onSubmit: (body: string) => Promise<void>;
  onCancel?: () => void;
}) {
  const [text, setText] = useState(initial);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const body = text.trim();
  // Counted in characters, as the API does, not in UTF-16 units.
  const length = [...body].length;

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSubmit(body);
      setText("");
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={send} className="stack" aria-label={label}>
      <label>
        {label}
        <textarea value={text} onChange={(event) => setText(event.target.value)} rows={3} disabled={busy} />
      </label>
      <span className={length > BODY_MAX ? "fail" : "muted"}>
        {length} / {BODY_MAX}
      </span>
      {error !== null && <ErrorText error={error} />}
      <div className="row">
        <button type="submit" disabled={busy || length === 0 || length > BODY_MAX}>
          {submit}
        </button>
        {onCancel && (
          <button type="button" className="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}
