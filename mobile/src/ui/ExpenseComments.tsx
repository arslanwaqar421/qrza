import { useCallback, useEffect, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import {
  canChangeComment,
  type Comment,
  COMMENT_BODY_MAX,
  deleteComment,
  editComment,
  listComments,
  postComment,
  whyCantComment,
} from "../api/comments";
import { ApiError, messageFor } from "../api/errors";
import type { Expense } from "../api/expenses";
import type { Group } from "../api/groups";
import type { Participant } from "../api/participants";
import type { GroupWorkspace } from "../api/workspaces";
import { formatAgo } from "../data/dates";
import { cleanMultiline, reasonError } from "../data/textRules";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { TextField } from "./TextField";
import { Picture } from "./Picture";
import { makeStyles, radius, space } from "./theme";

type Props = {
  workspaceId: string;
  expense: Expense;
  workspace: GroupWorkspace;
  group: Group;
  participants: Participant[];
  myId: string | null;
  /** Changes when the screen is pulled to refresh, so the thread reloads too. */
  refreshToken: number;
};

/** The count shows once the body is within this many characters of the limit. */
const COUNTER_FROM = COMMENT_BODY_MAX - 200;

/** The thread of comments on an expense, with its composer. */
export function ExpenseComments({
  workspaceId,
  expense,
  workspace,
  group,
  participants,
  myId,
  refreshToken,
}: Props) {
  const styles = useStyles();
  const expenseId = expense.id;
  const [items, setItems] = useState<Comment[]>([]);
  const [next, setNext] = useState<string | null>(null);
  // The load the data on screen answers, so a newer request reads as loading with no state set in the effect.
  const [loadedKey, setLoadedKey] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [reloads, setReloads] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [draft, setDraft] = useState("");
  const [replyTo, setReplyTo] = useState<Comment | null>(null);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);

  const loadKey = `${workspaceId}/${expenseId}/${reloads}/${refreshToken}`;
  const loading = loadedKey !== loadKey;

  useEffect(() => {
    const controller = new AbortController();
    listComments(workspaceId, expenseId, {}, controller.signal)
      .then((page) => {
        if (controller.signal.aborted) return;
        setItems(page.data);
        setNext(page.next_cursor);
        setLoadError(null);
        setLoadedKey(loadKey);
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        setLoadError(reason);
        setLoadedKey(loadKey);
      });
    return () => controller.abort();
  }, [workspaceId, expenseId, loadKey]);

  const reload = useCallback(() => setReloads((n) => n + 1), []);

  const cannot = whyCantComment(expense, myId, workspace, group, participants);
  const authors = new Map<string, string>();
  for (const person of participants) authors.set(person.user_id, person.display_name);

  function authorName(comment: Comment): string {
    const author = comment.author;
    if (!author) return "Former participant";
    if (author.id === myId) return "You";
    return author.display_name ?? authors.get(author.id) ?? "Former participant";
  }

  /** Runs one write; a 404 or 409 reloads the thread, as it has moved on. */
  async function run(action: () => Promise<void>): Promise<boolean> {
    if (inFlight.current) return false;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      await action();
      return true;
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
      if (error instanceof ApiError && (error.status === 404 || error.status === 409)) reload();
      return false;
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const replace = (updated: Comment) =>
    setItems((list) => list.map((c) => (c.id === updated.id ? updated : c)));

  async function showMore() {
    if (!next || inFlight.current) return;
    await run(async () => {
      const page = await listComments(workspaceId, expenseId, { cursor: next });
      setItems((list) => [...list, ...page.data]);
      setNext(page.next_cursor);
    });
  }

  const draftProblem = reasonError(draft, COMMENT_BODY_MAX);
  const draftCount = [...cleanMultiline(draft)].length;

  async function send() {
    if (draftProblem) return;
    const body = cleanMultiline(draft);
    const parentId = replyTo?.id;
    const done = await run(async () => {
      const created = await postComment(
        workspaceId,
        expenseId,
        parentId ? { body, parent_id: parentId } : { body },
      );
      setItems((list) => [...list, created]);
    });
    if (done) {
      setDraft("");
      setReplyTo(null);
      AccessibilityInfo.announceForAccessibility("Comment added");
    }
  }

  async function save() {
    if (!editing || reasonError(editing.text, COMMENT_BODY_MAX)) return;
    const { id, text } = editing;
    const done = await run(async () => {
      replace(await editComment(workspaceId, id, cleanMultiline(text)));
    });
    if (done) setEditing(null);
  }

  function confirmDelete(comment: Comment) {
    Alert.alert(
      "Delete this comment?",
      "It is replaced by a note that a comment was deleted, for everyone.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Delete",
          style: "destructive",
          onPress: () =>
            run(async () => {
              await deleteComment(workspaceId, comment.id);
              replace({ ...comment, deleted: true, author: null, body: null });
            }),
        },
      ],
      { cancelable: true },
    );
  }

  function renderComment(comment: Comment, reply: boolean) {
    if (comment.deleted) {
      return (
        <View key={comment.id} style={[styles.comment, reply ? styles.reply : null]}>
          <Text style={styles.muted}>Comment deleted</Text>
        </View>
      );
    }
    const may = canChangeComment(comment, myId, expense, workspace, group);
    const isEditing = editing?.id === comment.id;
    const editProblem = isEditing ? reasonError(editing.text, COMMENT_BODY_MAX) : undefined;
    return (
      <View
        key={comment.id}
        style={[styles.comment, reply ? styles.reply : null]}
        accessibilityLabel={reply ? "Reply comment" : undefined}
      >
        <View style={styles.who}>
          <Picture
            name={authorName(comment)}
            id={comment.author?.avatar_id}
            kind="person"
            size={28}
          />
          <Text style={styles.meta}>
            {`${authorName(comment)} · ${formatAgo(comment.created_at)}`}
            {comment.edited_at ? " (edited)" : ""}
          </Text>
        </View>
        {isEditing ? (
          <>
            <TextField
              label="Edit comment"
              value={editing.text}
              onChangeText={(text) => setEditing({ id: comment.id, text })}
              multiline
              maxLength={COMMENT_BODY_MAX * 2}
              editable={!busy}
            />
            <View style={styles.actions}>
              <Button title="Save" onPress={save} busy={busy} disabled={!!editProblem} />
              <Button
                title="Cancel"
                variant="secondary"
                onPress={() => setEditing(null)}
                disabled={busy}
              />
            </View>
          </>
        ) : (
          <>
            <Text style={styles.body}>{comment.body}</Text>
            <View style={styles.actions}>
              {!reply && !cannot ? (
                <Button
                  title="Reply"
                  variant="secondary"
                  onPress={() => setReplyTo(comment)}
                  disabled={busy}
                />
              ) : null}
              {may.edit ? (
                <Button
                  title="Edit"
                  variant="secondary"
                  onPress={() => setEditing({ id: comment.id, text: comment.body ?? "" })}
                  disabled={busy}
                />
              ) : null}
              {may.delete ? (
                <Button
                  title="Delete"
                  variant="danger"
                  onPress={() => confirmDelete(comment)}
                  disabled={busy}
                />
              ) : null}
            </View>
          </>
        )}
      </View>
    );
  }

  const top = items.filter((c) => c.parent_id === null);
  const replies = (parent: Comment) => items.filter((c) => c.parent_id === parent.id);
  // A reply whose parent isn't in the loaded pages yet stays visible, at the top level.
  const known = new Set(top.map((c) => c.id));
  const orphans = items.filter((c) => c.parent_id !== null && !known.has(c.parent_id));

  return (
    <View style={styles.section}>
      <Text style={styles.heading} accessibilityRole="header">
        Comments
      </Text>
      <Notice message={notice} />
      {loadError && !loading && items.length === 0 ? (
        <>
          <Text style={styles.muted} accessibilityRole="alert">
            {messageFor(loadError)}
          </Text>
          <Button title="Try again" variant="secondary" onPress={reload} />
        </>
      ) : loading && items.length === 0 ? (
        <Text style={styles.muted}>Loading comments…</Text>
      ) : items.length === 0 ? (
        <Text style={styles.muted}>No comments yet.</Text>
      ) : (
        <View style={styles.thread}>
          {top.map((comment) => (
            <View key={comment.id} style={styles.thread}>
              {renderComment(comment, false)}
              {replies(comment).map((child) => renderComment(child, true))}
            </View>
          ))}
          {orphans.map((comment) => renderComment(comment, true))}
        </View>
      )}
      {next ? (
        <Button title="Show more" variant="secondary" onPress={showMore} disabled={busy} />
      ) : null}

      {cannot ? (
        <Text style={styles.muted}>{cannot}</Text>
      ) : (
        <View style={styles.composer}>
          {replyTo ? (
            <View style={styles.actions}>
              <Text style={styles.muted}>{`Replying to ${authorName(replyTo)}`}</Text>
              <Button
                title="Cancel reply"
                variant="secondary"
                onPress={() => setReplyTo(null)}
                disabled={busy}
              />
            </View>
          ) : null}
          <TextField
            label="Add a comment"
            value={draft}
            onChangeText={setDraft}
            multiline
            // maxLength counts UTF-16 units (an emoji is two); the validator counts characters.
            maxLength={COMMENT_BODY_MAX * 2}
            editable={!busy}
            placeholder="Everyone on this expense can read this."
          />
          {draftCount >= COUNTER_FROM ? (
            <Text style={draftProblem ? styles.over : styles.muted}>
              {`${draftCount} / ${COMMENT_BODY_MAX}`}
            </Text>
          ) : null}
          <Button title="Send" onPress={send} busy={busy} disabled={!!draftProblem} />
        </View>
      )}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  section: { gap: space.xs },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  muted: { fontSize: 15, color: colors.muted },
  over: { fontSize: 14, color: colors.danger },
  thread: { gap: space.xs },
  comment: {
    gap: space.xs,
    paddingVertical: 12,
    paddingHorizontal: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  reply: { marginLeft: space.lg },
  who: { flexDirection: "row", alignItems: "center", gap: 8 },
  meta: { flex: 1, fontSize: 14, color: colors.muted },
  body: { fontSize: 15, color: colors.text },
  actions: { gap: space.xs },
  composer: { gap: space.xs, marginTop: space.xs },
}));
