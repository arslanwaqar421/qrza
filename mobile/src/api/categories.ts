/** A workspace's expense categories: the system set plus its own. */

import { segment } from "./http";
import { allPages } from "./paging";

export type Category = {
  id: string;
  name: string;
  icon: string;
  color: string;
  system: boolean;
};

export function listCategories(workspaceId: string, signal?: AbortSignal): Promise<Category[]> {
  return allPages<Category>(`/workspaces/${segment(workspaceId)}/categories`, signal);
}
