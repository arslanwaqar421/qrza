/** GET {ws}/dashboard (API spec 6.1): the workspace home's totals for the signed-in user. */

import { session } from "../auth/session";
import type { ActivityItem } from "./activity";
import { segment } from "./http";

export type Dashboard = {
  currency: string;
  /** Open now, netted per person; `net` is signed: positive when others owe you more. */
  outstanding: { owed_to_me: string; i_owe: string; net: string };
  /** Payments to you waiting for your confirmation. */
  pending_to_confirm: number;
  /** Your payments waiting for the recipient. */
  pending_awaiting: number;
  /** Newest first, from the groups you take part in (never through oversight). */
  recent_activity: ActivityItem[];
};

export function getDashboard(workspaceId: string, signal?: AbortSignal): Promise<Dashboard> {
  return session.authorized<Dashboard>(`/workspaces/${segment(workspaceId)}/dashboard`, { signal });
}
