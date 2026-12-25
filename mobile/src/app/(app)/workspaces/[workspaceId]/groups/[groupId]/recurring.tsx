import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { ApiError, messageFor } from "../../../../../../api/errors";
import { loadGroupWithWorkspace } from "../../../../../../api/groups";
import { listParticipants } from "../../../../../../api/participants";
import {
  endRecurring,
  listRecurring,
  pauseRecurring,
  type RecurringAction,
  recurringActions,
  type RecurringExpense,
  recurringFailureText,
  RECURRING_STATUS_LABELS,
  resumeRecurring,
  scheduleText,
  skipRecurring,
} from "../../../../../../api/recurring";
import { useSession } from "../../../../../../auth/useSession";
import { formatDay } from "../../../../../../data/dates";
import { formatAmount } from "../../../../../../data/money";
import { useQuery } from "../../../../../../data/useQuery";
import { Button } from "../../../../../../ui/Button";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { Screen } from "../../../../../../ui/Screen";
import { makeStyles, radius, space } from "../../../../../../ui/theme";

const ACTION_LABELS: Record<RecurringAction, string> = {
  pause: "Pause",
  resume: "Resume",
  skip: "Skip next",
  delete: "Delete",
};

/** The statuses after which the item may no longer be as shown. */
const STALE = new Set([403, 404, 409]);

/** The group's recurring and scheduled expenses, with what can be done to each. */
export default function GroupRecurring() {
  const styles = useStyles();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<{
    workspaceId: string;
    groupId: string;
  }>();
  const load = useCallback(
    async (signal: AbortSignal) => {
      const [{ workspace, group }, participants, items] = await Promise.all([
        loadGroupWithWorkspace(workspaceId, groupId, signal),
        listParticipants(workspaceId, groupId, signal),
        listRecurring(workspaceId, groupId, signal),
      ]);
      return { workspace, group, participants, items };
    },
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const data = query.data;

  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const inFlight = useRef(false);

  async function run(key: string, action: () => Promise<unknown>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(key);
    setNotice(null);
    try {
      await action();
      query.reload();
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
      if (error instanceof ApiError && STALE.has(error.status)) query.reload();
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  function confirm(title: string, message: string, label: string, onPress: () => void) {
    Alert.alert(title, message, [
      { text: "Cancel", style: "cancel" },
      { text: label, style: "destructive", onPress },
    ]);
  }

  function act(item: RecurringExpense, action: RecurringAction) {
    const key = `${item.id}:${action}`;
    const { title } = item.template;
    if (action === "pause") {
      run(key, () => pauseRecurring(workspaceId, item.id));
    } else if (action === "resume") {
      const resume = () => run(key, () => resumeRecurring(workspaceId, item.id));
      // The API's dates are UTC days, and resuming never adds a day that has passed.
      if (item.rule === "once" && item.start_date < new Date().toISOString().slice(0, 10)) {
        confirm(
          `Resume ${title}?`,
          "Its date has passed, so resuming ends it without adding it.",
          "Resume",
          resume,
        );
      } else resume();
    } else if (action === "skip") {
      const date = item.next_occurrence;
      if (!date) return;
      confirm(`Skip ${title}?`, `It won't be added on ${formatDay(date)}.`, "Skip", () =>
        run(key, () => skipRecurring(workspaceId, item.id, date)),
      );
    } else {
      confirm(
        `Delete ${title}?`,
        "No more expenses will be added. Those already added stay.",
        "Delete",
        () => run(key, () => endRecurring(workspaceId, item.id)),
      );
    }
  }

  const names = new Map<string, string>();
  for (const participant of data?.participants ?? []) {
    names.set(participant.user_id, participant.display_name);
  }
  const creator = (userId: string) =>
    userId === myId ? "You" : (names.get(userId) ?? "Former participant");
  const today = new Date().toISOString().slice(0, 10);

  return (
    <Screen>
      <Stack.Screen options={{ title: "Recurring" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={query.reload}
      >
        <Notice message={notice} />
        {data && data.items.length === 0 ? (
          <Text style={styles.muted}>No recurring or scheduled expenses yet.</Text>
        ) : null}
        {data?.items.map((item) => {
          const ended = item.status === "ended";
          const skipped = ended ? [] : item.skipped_dates.filter((day) => day >= today);
          const actions = recurringActions(
            item,
            myId,
            data.workspace,
            data.group,
            data.participants,
          );
          return (
            <View key={item.id} style={styles.item}>
              <Text style={styles.title}>{item.template.title}</Text>
              <Text style={styles.text}>
                {formatAmount(item.template.amount.amount, item.template.amount.currency)}
              </Text>
              <Text style={styles.text}>{scheduleText(item.rule, item.interval)}</Text>
              {!ended && item.next_occurrence ? (
                <Text style={styles.text}>{`Next: ${formatDay(item.next_occurrence)}`}</Text>
              ) : null}
              {item.end_date ? (
                <Text style={styles.text}>{`Ends on ${formatDay(item.end_date)}`}</Text>
              ) : null}
              {skipped.length > 0 ? (
                <Text style={styles.text}>{`Skipping ${skipped.map(formatDay).join(", ")}`}</Text>
              ) : null}
              <Text style={styles.muted}>{`Created by ${creator(item.created_by)}`}</Text>
              <Text style={styles.muted}>
                {RECURRING_STATUS_LABELS[item.status] ?? "Unknown"}
              </Text>
              {item.last_error_code ? (
                <Text style={styles.error}>{recurringFailureText(item.last_error_code)}</Text>
              ) : null}
              {actions.map((action) => (
                <Button
                  key={action}
                  title={ACTION_LABELS[action]}
                  variant={action === "delete" ? "danger" : "secondary"}
                  accessibilityLabel={`${ACTION_LABELS[action]} ${item.template.title}`}
                  onPress={() => act(item, action)}
                  busy={busy === `${item.id}:${action}`}
                  disabled={busy !== null || query.loading}
                />
              ))}
            </View>
          );
        })}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  item: { gap: space.xs, padding: space.md, borderRadius: radius.md, backgroundColor: colors.surface },
  title: { fontSize: 16, fontWeight: "600", color: colors.text },
  text: { fontSize: 14, color: colors.text },
  muted: { fontSize: 14, color: colors.muted },
  error: { fontSize: 14, color: colors.danger },
}));
