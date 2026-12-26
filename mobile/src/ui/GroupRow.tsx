import { useRouter } from "expo-router";

import { type HomeGroup, isArchived } from "../api/home";
import { groupPlace, netParts } from "../data/home";
import { GroupTile, MoneyRow } from "./MoneyRow";

/** A group with where it leaves the signed-in person; opens it. */
export function GroupRow({
  group,
  inWorkspace = false,
}: {
  group: HomeGroup;
  /** Listed under its workspace's name, which needn't be said again. */
  inWorkspace?: boolean;
}) {
  const router = useRouter();
  const place = inWorkspace ? (isArchived(group) ? "Archived" : group.currency) : groupPlace(group);
  return (
    <MoneyRow
      leading={<GroupTile name={group.group_name} imageId={group.image_id} />}
      title={group.group_name}
      subtitle={place}
      {...netParts(group.net, group.currency)}
      onPress={() =>
        router.push({
          pathname: "/workspaces/[workspaceId]/groups/[groupId]",
          params: { workspaceId: group.workspace_id, groupId: group.group_id },
        })
      }
    />
  );
}
