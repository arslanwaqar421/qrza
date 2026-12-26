import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback } from "react";

import { actorName, listGroupActivity } from "../../../../../../api/activity";
import { useSession } from "../../../../../../auth/useSession";
import { formatMoment } from "../../../../../../data/dates";
import { ActivityFeed } from "../../../../../../ui/ActivityFeed";
import { Screen } from "../../../../../../ui/Screen";

/**
 * The group's timeline, newest first: expenses and edits, payments, write-offs,
 * people coming and going, settings, and reads by workspace admins.
 */
export default function GroupActivity() {
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<{
    workspaceId: string;
    groupId: string;
  }>();
  const load = useCallback(
    (cursor: string | null, signal: AbortSignal) =>
      listGroupActivity(workspaceId, groupId, cursor, signal),
    [workspaceId, groupId],
  );
  return (
    <Screen>
      <Stack.Screen options={{ title: "Activity" }} />
      <ActivityFeed
        load={load}
        empty="Nothing has happened in this group yet."
        meta={(item) => `${actorName(item, myId)} · ${formatMoment(item.created_at)}`}
      />
    </Screen>
  );
}
