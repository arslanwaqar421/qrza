/** The signed-in person's home and activity, across every workspace they are in. */

import { session } from "../auth/session";
import { ACTIVITY_PAGE_LIMIT, type ActivityItem } from "./activity";
import type { Money, PersonRef } from "./expenses";
import type { CursorPage } from "./paging";
import type { Role } from "./workspaces";

/** What is open now in one currency; amounts in two currencies are never added up. */
export type Total = {
  currency: string;
  owed_to_me: string;
  i_owe: string;
  /** Signed decimal text: positive when the person is owed overall. */
  net: string;
};

/** A payment to the signed-in person that waits for them to say it arrived. */
export type WaitingPayment = {
  settlement_id: string;
  workspace_id: string;
  group_id: string;
  group_name: string;
  payer: PersonRef;
  amount: Money;
  created_at: string;
};

export type HomeGroup = {
  workspace_id: string;
  workspace_name: string;
  workspace_status: "active" | "archived";
  /** "external" is a guest: in the group, not in its workspace. */
  role: Role | "external";
  /** Who invited a guest; null for a member. */
  shared_by: string | null;
  group_id: string;
  group_name: string;
  group_status: "active" | "archived";
  image_id: string | null;
  currency: string;
  /** Signed decimal text: positive when the person is owed. */
  net: string;
  last_activity_at: string;
};

export type Home = {
  /** One per currency, the main one first. */
  totals: Total[];
  /** Newest first. */
  waiting: WaitingPayment[];
  /** Every group, the last used first. */
  groups: HomeGroup[];
};

export function getHome(signal?: AbortSignal): Promise<Home> {
  return session.authorized<Home>("/me/home", { signal });
}

export type PlacedActivity = ActivityItem & {
  workspace_id: string;
  group_id: string | null;
  group_name: string;
};

/** The newest page of what happened in all their groups, or the one after `cursor`. */
export function listMyActivity(
  cursor: string | null = null,
  signal?: AbortSignal,
): Promise<CursorPage<PlacedActivity>> {
  return session.authorized<CursorPage<PlacedActivity>>("/me/activity", {
    query: cursor ? { limit: ACTIVITY_PAGE_LIMIT, cursor } : { limit: ACTIVITY_PAGE_LIMIT },
    signal,
  });
}

export function isArchived(group: Pick<HomeGroup, "group_status" | "workspace_status">): boolean {
  return group.group_status === "archived" || group.workspace_status === "archived";
}

/** Where an expense can be added; the server still decides. */
export function canAddTo(group: HomeGroup): boolean {
  return !isArchived(group) && group.role !== "viewer";
}
