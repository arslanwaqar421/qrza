import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, StyleSheet, Text, View } from "react-native";

import { type ActivityItem, actorName, listGroupActivity } from "../../../../../../api/activity";
import { AbortedError, messageFor } from "../../../../../../api/errors";
import type { CursorPage } from "../../../../../../api/paging";
import { useSession } from "../../../../../../auth/useSession";
import { formatMoment } from "../../../../../../data/dates";
import { useQuery } from "../../../../../../data/useQuery";
import { useScreenFocus } from "../../../../../../data/useScreenFocus";
import { Button } from "../../../../../../ui/Button";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { Screen } from "../../../../../../ui/Screen";
import { colors, space } from "../../../../../../ui/theme";

/** Older pages, kept with the first page they follow. */
type Older = { first: CursorPage<ActivityItem>; items: ActivityItem[]; next: string | null };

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
    (signal: AbortSignal) => listGroupActivity(workspaceId, groupId, null, signal),
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const [older, setOlder] = useState<Older | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const moreRequest = useRef<AbortController | null>(null);

  // An "Older" load still running when the screen leaves is cancelled.
  useScreenFocus(
    useCallback(
      () => () => {
        moreRequest.current?.abort();
        moreRequest.current = null;
      },
      [],
    ),
  );

  const first = query.data;
  // Older pages loaded after an earlier first page are dropped when it reloads.
  const extra = first && older?.first === first ? older : null;
  const next = extra ? extra.next : (first?.next_cursor ?? null);
  const items: ActivityItem[] = [];
  const seen = new Set<string>();
  // Never show one twice, whatever the pages hold.
  for (const item of [...(first?.data ?? []), ...(extra?.items ?? [])]) {
    if (seen.has(item.id)) continue;
    seen.add(item.id);
    items.push(item);
  }

  async function loadOlder() {
    if (inFlight.current || !first || next === null) return;
    const controller = new AbortController();
    moreRequest.current = controller;
    inFlight.current = true;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await listGroupActivity(workspaceId, groupId, next, controller.signal);
      if (controller.signal.aborted) return;
      setOlder({ first, items: [...(extra?.items ?? []), ...page.data], next: page.next_cursor });
    } catch (error) {
      if (controller.signal.aborted || error instanceof AbortedError) return;
      const message = messageFor(error);
      setMoreError(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      if (moreRequest.current === controller) moreRequest.current = null;
      inFlight.current = false;
      setLoadingMore(false);
    }
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Activity" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={first !== undefined}
        onRetry={query.reload}
      >
        {first && items.length === 0 ? (
          <Text style={styles.muted}>Nothing has happened in this group yet.</Text>
        ) : null}
        {items.length > 0 ? (
          <View style={styles.list}>
            {items.map((item) => (
              // Summaries can be long, so they wrap instead of being cut like a Row's title.
              <View key={item.id} style={styles.item} accessible>
                <Text style={styles.summary}>{item.summary}</Text>
                <Text style={styles.meta}>
                  {`${actorName(item, myId)} · ${formatMoment(item.created_at)}`}
                </Text>
              </View>
            ))}
          </View>
        ) : null}
        <Notice message={moreError} />
        {next !== null ? (
          <Button title="Show older" variant="secondary" onPress={loadOlder} busy={loadingMore} />
        ) : null}
      </Loadable>
    </Screen>
  );
}

const styles = StyleSheet.create({
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
  item: {
    gap: 2,
    paddingVertical: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.border,
  },
  summary: { fontSize: 16, color: colors.text },
  meta: { fontSize: 13, color: colors.muted },
});
