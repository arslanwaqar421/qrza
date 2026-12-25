/** Comments on an expense (API spec 8.1), as the signed-in user. Bodies are never logged. */

import { session } from "../auth/session";
import type { Expense } from "./expenses";
import type { Group } from "./groups";
import { segment } from "./http";
import type { CursorPage } from "./paging";
import type { Participant } from "./participants";
import type { GroupWorkspace } from "./workspaces";

/** The API's limit on a comment's body, in characters. */
export const COMMENT_BODY_MAX = 2000;
/** One page of a thread; "Show more" asks for the next. */
export const COMMENT_PAGE_LIMIT = 50;

export type CommentAuthor = {
  id: string;
  display_name: string | null;
  avatar_id?: string | null;
};

/** A deleted comment keeps its place with `author` and `body` null. */
export type Comment = {
  id: string;
  expense_id: string;
  parent_id: string | null;
  author: CommentAuthor | null;
  body: string | null;
  deleted: boolean;
  created_at: string;
  edited_at: string | null;
};

const workspacePath = (workspaceId: string) => `/workspaces/${segment(workspaceId)}`;
const commentPath = (workspaceId: string, commentId: string) =>
  `${workspacePath(workspaceId)}/comments/${segment(commentId)}`;

/** One page of an expense's comments, oldest first: the first page, or the one after `cursor`. */
export function listComments(
  workspaceId: string,
  expenseId: string,
  { cursor = null, limit = COMMENT_PAGE_LIMIT }: { cursor?: string | null; limit?: number } = {},
  signal?: AbortSignal,
): Promise<CursorPage<Comment>> {
  return session.authorized<CursorPage<Comment>>(
    `${workspacePath(workspaceId)}/expenses/${segment(expenseId)}/comments`,
    { query: cursor ? { limit, cursor } : { limit }, signal },
  );
}

export function postComment(
  workspaceId: string,
  expenseId: string,
  input: { body: string; parent_id?: string },
): Promise<Comment> {
  return session.authorized<Comment>(
    `${workspacePath(workspaceId)}/expenses/${segment(expenseId)}/comments`,
    { method: "POST", body: input },
  );
}

export function editComment(
  workspaceId: string,
  commentId: string,
  body: string,
): Promise<Comment> {
  return session.authorized<Comment>(commentPath(workspaceId, commentId), {
    method: "PATCH",
    body: { body },
  });
}

export function deleteComment(workspaceId: string, commentId: string): Promise<void> {
  return session.authorized<void>(commentPath(workspaceId, commentId), { method: "DELETE" });
}

// What to offer; the server decides.

/**
 * Why the signed-in person can't add a comment, or null when they can: the
 * expense is active, the group and workspace are active, they are not a
 * Viewer (by workspace or group role), and they are on the expense (its
 * creator, a payer or in the split).
 */
export function whyCantComment(
  expense: Pick<Expense, "status" | "created_by" | "payers" | "splits">,
  me: string | null,
  workspace: Pick<GroupWorkspace, "status" | "role">,
  group: Pick<Group, "status">,
  participants: Pick<Participant, "user_id" | "role" | "status">[],
): string | null {
  if (expense.status === "reversed") {
    return "This expense has been reversed, so it can't take new comments.";
  }
  if (workspace.status !== "active") return "This workspace is archived, so it can't take new comments.";
  if (group.status !== "active") return "This group is archived, so it can't take new comments.";
  const mine = participants.find((p) => p.user_id === me && p.status === "active");
  if (workspace.role === "viewer" || mine?.role === "viewer") {
    return "Viewers can read comments but can't add them.";
  }
  const onExpense =
    me !== null &&
    (expense.created_by.id === me ||
      expense.payers.some((payer) => payer.user_id === me) ||
      expense.splits.some((line) => line.user_id === me));
  if (!onExpense) return "Only people on this expense can comment on it.";
  return null;
}

/**
 * What the signed-in person may do to a comment: only their own, never a
 * deleted one. A reversed expense takes no edits but still lets them delete;
 * an archived group or workspace allows neither.
 */
export function canChangeComment(
  comment: Pick<Comment, "author" | "deleted">,
  me: string | null,
  expense: Pick<Expense, "status">,
  workspace: Pick<GroupWorkspace, "status">,
  group: Pick<Group, "status">,
): { edit: boolean; delete: boolean } {
  const none = { edit: false, delete: false };
  if (comment.deleted || me === null || comment.author?.id !== me) return none;
  if (workspace.status !== "active" || group.status !== "active") return none;
  return { edit: expense.status === "active", delete: true };
}
