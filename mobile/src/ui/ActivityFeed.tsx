import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Pressable, StyleSheet, Text, View } from "react-native";

import type { ActivityItem } from "../api/activity";
import { AbortedError, messageFor } from "../api/errors";
import type { CursorPage } from "../api/paging";
import { useQuery } from "../data/useQuery";
import { useScreenFocus } from "../data/useScreenFocus";
import { Button } from "./Button";
import { Loadable } from "./Loadable";
import { Notice } from "./Notice";
import { makeStyles } from "./theme";

/** Older pages, kept with the first page they follow. */
type Older<T> = { first: CursorPage<T>; items: T[]; next: string | null };

type Props<T> = {
  /** The newest page, or the one after a cursor. Pass a stable function. */
  load: (cursor: string | null, signal: AbortSignal) => Promise<CursorPage<T>>;
  empty: string;
  /** Who, where and when, under what happened. */
  meta: (item: T) => string;
  onOpen?: (item: T) => void;
};

/** What happened, newest first, with older pages on request. */
export function ActivityFeed<T extends ActivityItem>({ load, empty, meta, onOpen }: Props<T>) {
  const styles = useStyles();
  const loadFirst = useCallback((signal: AbortSignal) => load(null, signal), [load]);
  const query = useQuery(loadFirst);
  const [older, setOlder] = useState<Older<T> | null>(null);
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
  const items: T[] = [];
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
      const page = await load(next, controller.signal);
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
    <Loadable
      loading={query.loading}
      error={query.error}
      hasData={first !== undefined}
      onRetry={query.reload}
    >
      {first && items.length === 0 ? <Text style={styles.muted}>{empty}</Text> : null}
      <View>
        {items.map((item) => {
          // Summaries can be long, so they wrap instead of being cut like a Row's title.
          const body = (
            <>
              <Text style={styles.summary}>{item.summary}</Text>
              <Text style={styles.meta}>{meta(item)}</Text>
            </>
          );
          return onOpen ? (
            <Pressable
              key={item.id}
              accessibilityRole="button"
              onPress={() => onOpen(item)}
              style={({ pressed }) => [styles.item, pressed ? styles.pressed : null]}
            >
              {body}
            </Pressable>
          ) : (
            <View key={item.id} style={styles.item} accessible>
              {body}
            </View>
          );
        })}
      </View>
      <Notice message={moreError} />
      {next !== null ? (
        <Button title="Show older" variant="secondary" onPress={loadOlder} busy={loadingMore} />
      ) : null}
    </Loadable>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
  item: {
    minHeight: 56,
    gap: 2,
    justifyContent: "center",
    paddingVertical: 12,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.border,
  },
  pressed: { opacity: 0.6 },
  summary: { fontSize: 16, color: colors.text },
  meta: { fontSize: 13, color: colors.muted },
}));
