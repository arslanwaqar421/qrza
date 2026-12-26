import { useRouter } from "expo-router";

import { actorName } from "../../../api/activity";
import { listMyActivity, type PlacedActivity } from "../../../api/home";
import { useSession } from "../../../auth/useSession";
import { formatAgo } from "../../../data/dates";
import { ActivityFeed } from "../../../ui/ActivityFeed";
import { Heading } from "../../../ui/Heading";
import { Screen } from "../../../ui/Screen";

/** What happened in every group the person is in, newest first. */
export default function Activity() {
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;

  function open({ workspace_id: workspaceId, group_id: groupId, ...item }: PlacedActivity) {
    if (item.entity_type === "expense" && item.entity_id) {
      router.push({
        pathname: "/workspaces/[workspaceId]/expenses/[expenseId]",
        params: { workspaceId, expenseId: item.entity_id },
      });
    } else if (item.entity_type === "settlement" && item.entity_id) {
      router.push({
        pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
        params: { workspaceId, settlementId: item.entity_id },
      });
    } else if (groupId) {
      router.push({
        pathname: "/workspaces/[workspaceId]/groups/[groupId]",
        params: { workspaceId, groupId },
      });
    }
  }

  return (
    <Screen tab>
      <Heading>Activity</Heading>
      <ActivityFeed
        load={listMyActivity}
        empty="Nothing has happened in your groups yet."
        meta={(item) =>
          `${actorName(item, myId)} · ${item.group_name} · ${formatAgo(item.created_at)}`
        }
        onOpen={open}
      />
    </Screen>
  );
}
