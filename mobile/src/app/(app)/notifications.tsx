import { Stack, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Linking, Text, View } from "react-native";

import { messageFor } from "../../api/errors";
import {
  type AppNotification,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from "../../api/notifications";
import { formatMoment } from "../../data/dates";
import { useQuery } from "../../data/useQuery";
import { useScreenFocus } from "../../data/useScreenFocus";
import { enablePush, pushStatus, type PushStatus } from "../../notifications/push";
import { targetFor } from "../../notifications/targets";
import { Button } from "../../ui/Button";
import { Loadable } from "../../ui/Loadable";
import { Notice } from "../../ui/Notice";
import { Row } from "../../ui/Row";
import { Screen } from "../../ui/Screen";
import { makeStyles, radius, space } from "../../ui/theme";

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

/** Turning push on for this phone, when the build supports it. */
function PushCard() {
  const styles = useStyles();
  const [status, setStatus] = useState<PushStatus | null>(null);
  const [busy, setBusy] = useState(false);

  useScreenFocus(
    useCallback(() => {
      let live = true;
      void (async () => {
        let next = await pushStatus();
        // Allowed before: register quietly instead of offering a button (after
        // a recent failure this doesn't try again, and the button shows).
        if (next === "failed") next = await enablePush({ ask: false });
        if (live) setStatus(next);
      })();
      return () => {
        live = false;
      };
    }, []),
  );

  async function turnOn() {
    setBusy(true);
    try {
      const next = await enablePush({ ask: true });
      setStatus(next);
      if (next === "on") announce("Push notifications are on");
    } finally {
      setBusy(false);
    }
  }

  if (status === null || status === "unavailable" || status === "on") return null;
  return (
    <View style={styles.card}>
      {status === "ask" ? (
        <>
          <Text style={styles.body}>
            Get a notification on this phone when someone adds an expense or answers a payment.
          </Text>
          <Button title="Turn on notifications" onPress={() => void turnOn()} busy={busy} />
        </>
      ) : null}
      {status === "blocked" ? (
        <>
          <Text style={styles.body}>
            {"Notifications are off for QRZA in your phone's settings."}
          </Text>
          <Button
            title="Open settings"
            variant="secondary"
            onPress={() => void Linking.openSettings()}
          />
        </>
      ) : null}
      {status === "failed" ? (
        <>
          <Text style={styles.body}>
            {"Couldn't set up notifications on this phone just now. You can try again."}
          </Text>
          <Button
            title="Try again"
            variant="secondary"
            onPress={() => void turnOn()}
            busy={busy}
          />
        </>
      ) : null}
    </View>
  );
}

/** The signed-in person's notifications across workspaces, newest first. */
export default function Notifications() {
  const styles = useStyles();
  const router = useRouter();
  const load = useCallback((signal: AbortSignal) => listNotifications(signal), []);
  const query = useQuery(load);
  // Older pages, appended below the first; dropped whenever the first reloads.
  const [older, setOlder] = useState<{ base: unknown; items: AppNotification[]; next: string | null }>({
    base: null,
    items: [],
    next: null,
  });
  const [readIds, setReadIds] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<"all" | "more" | null>(null);
  const inFlight = useRef(false);

  const first = query.data;
  const extra = older.base === first ? older : null;
  const items = [...(first?.data ?? []), ...(extra?.items ?? [])];
  const next = extra ? extra.next : (first?.next_cursor ?? null);
  const isUnread = (item: AppNotification) => item.read_at === null && !readIds.has(item.id);
  const anyUnread = items.some(isUnread);

  function open(item: AppNotification) {
    if (isUnread(item)) {
      setReadIds((current) => new Set(current).add(item.id));
      void markNotificationRead(item.id).catch(() => undefined);
    }
    router.push(targetFor(item));
  }

  async function readAll() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy("all");
    setNotice(null);
    try {
      await markAllNotificationsRead();
      setReadIds(new Set(items.map((item) => item.id)));
      announce("All notifications marked as read");
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      announce(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  async function showOlder() {
    if (inFlight.current || next === null) return;
    inFlight.current = true;
    setBusy("more");
    setNotice(null);
    try {
      const page = await listNotifications(undefined, next);
      // Newer notifications shift the pages, so one already shown may come again.
      const shown = new Set(items.map((item) => item.id));
      const fresh = page.data.filter((item) => !shown.has(item.id));
      setOlder({ base: first, items: [...(extra?.items ?? []), ...fresh], next: page.next_cursor });
    } catch (error) {
      setNotice(messageFor(error));
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Notifications" }} />
      <PushCard />
      <Notice message={notice} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={first !== undefined}
        onRetry={query.reload}
      >
        {first && items.length === 0 ? (
          <Text style={styles.muted}>No notifications yet.</Text>
        ) : null}
        {anyUnread ? (
          <Button
            title="Mark all as read"
            variant="secondary"
            onPress={() => void readAll()}
            busy={busy === "all"}
            disabled={busy !== null}
          />
        ) : null}
        <View style={styles.list}>
          {items.map((item) => {
            const unread = isUnread(item);
            return (
              <Row
                key={item.id}
                title={item.title}
                subtitle={`${item.body} · ${formatMoment(item.created_at)}`}
                detail={unread ? "New" : undefined}
                onPress={() => open(item)}
                accessibilityLabel={`${unread ? "Unread. " : ""}${item.title}. ${item.body}. ${formatMoment(item.created_at)}`}
              />
            );
          })}
        </View>
        {next !== null ? (
          <Button
            title="Show older"
            variant="secondary"
            onPress={() => void showOlder()}
            busy={busy === "more"}
            disabled={busy !== null}
          />
        ) : null}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  card: { gap: space.xs, padding: space.md, borderRadius: radius.md, backgroundColor: colors.surface },
  body: { fontSize: 15, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
}));
