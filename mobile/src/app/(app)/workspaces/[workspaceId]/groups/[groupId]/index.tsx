import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { AbortedError, messageFor } from "../../../../../../api/errors";
import {
  EXPENSE_PAGE_LIMIT,
  EXPENSE_PAGE_MAX,
  type ExpenseSummary,
  listGroupExpenses,
  type PersonRef,
  whyCantAddExpense,
} from "../../../../../../api/expenses";
import {
  canManageGroup,
  canRestoreGroup,
  loadGroupWithWorkspace,
  restoreGroup,
} from "../../../../../../api/groups";
import {
  type Balance,
  GROUP_ROLE_LABELS,
  groupBalances,
  leaveGroup,
  listParticipants,
  type Participant,
  removeParticipant,
} from "../../../../../../api/participants";
import type { CursorPage } from "../../../../../../api/paging";
import {
  listSettlementsPage,
  METHOD_LABELS,
  STATUS_LABELS,
} from "../../../../../../api/settlements";
import { isGuest } from "../../../../../../api/sharedGroups";
import { useSession } from "../../../../../../auth/useSession";
import { formatDay, formatMoment } from "../../../../../../data/dates";
import { myNetText } from "../../../../../../data/expenseText";
import { direction, formatAmount, magnitude } from "../../../../../../data/money";
import { useQuery } from "../../../../../../data/useQuery";
import { useScreenFocus } from "../../../../../../data/useScreenFocus";
import { Button } from "../../../../../../ui/Button";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { Picture } from "../../../../../../ui/Picture";
import { Row } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";
import { makeStyles, space } from "../../../../../../ui/theme";

function balanceText(balance: Balance, currency: string): string {
  const way = direction(balance.net);
  if (way === "unknown") return "Balance unavailable";
  if (way === "settled") return "Settled up";
  const amount = formatAmount(magnitude(balance.net), currency);
  return way === "owed" ? `Gets back ${amount}` : `Owes ${amount}`;
}

export default function GroupHome() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<{
    workspaceId: string;
    groupId: string;
  }>();
  const load = useCallback(
    (signal: AbortSignal) => loadGroupWithWorkspace(workspaceId, groupId, signal),
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const workspace = query.data?.workspace;
  const group = query.data?.group;

  // People and balances load on their own, so a failure there keeps the group shown.
  const loadPeople = useCallback(
    async (signal: AbortSignal) => {
      const [participants, balances] = await Promise.all([
        listParticipants(workspaceId, groupId, signal),
        groupBalances(workspaceId, groupId, signal),
      ]);
      return { participants, balances };
    },
    [workspaceId, groupId],
  );
  const people = useQuery(loadPeople);

  const [notice, setNotice] = useState<{ kind: string; message: string } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const inFlight = useRef(false);

  // A guest has only the group: no reports, no recurring expenses and no
  // workspace to go back to.
  const guest = !!workspace && isGuest(workspace);
  const manageable = !!workspace && !!group && canManageGroup(workspace, group);
  const restorable = !!workspace && !!group && canRestoreGroup(workspace, group);
  const writable = workspace?.status === "active" && group?.status === "active";
  // A manager who is a workspace Member (the group's creator) can't remove an
  // Owner or Admin. Owners and Admins in a group always show as its managers,
  // and that creator is the only Member who does, so another manager here is
  // an Owner or Admin.
  const mayRemove = (participant: Participant) =>
    manageable &&
    participant.user_id !== myId &&
    !(workspace?.role === "member" && participant.role === "manager");
  // The server refuses to let the group's last manager leave.
  const lastManager =
    !!group?.is_manager &&
    !!people.data &&
    !people.data.participants.some((p) => p.user_id !== myId && p.role === "manager");

  async function run(kind: string, action: () => Promise<void>, after: () => void) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(kind);
    setNotice(null);
    try {
      await action();
      after();
    } catch (error) {
      const message = messageFor(error);
      setNotice({ kind, message });
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  function confirmRemove(participant: Participant) {
    Alert.alert(
      `Remove ${participant.display_name}?`,
      "They stop seeing this group. Open balances have to be settled or written off first.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Remove",
          style: "destructive",
          onPress: () =>
            run(
              participant.user_id,
              () => removeParticipant(workspaceId, groupId, participant.user_id),
              people.reload,
            ),
        },
      ],
    );
  }

  function confirmLeave() {
    if (!group) return;
    Alert.alert(
      `Leave ${group.name}?`,
      "You stop seeing this group. Your open balances here have to be settled or written off first. Someone who manages it can add you again.",
      [
        { text: "Cancel", style: "cancel" },
        {
          text: "Leave",
          style: "destructive",
          onPress: () =>
            run(
              "leave",
              () => leaveGroup(workspaceId, groupId),
              () =>
                guest
                  ? router.dismissTo("/")
                  : router.dismissTo({ pathname: "/workspaces/[workspaceId]", params: { workspaceId } }),
            ),
        },
      ],
    );
  }

  const currency = people.data?.balances.currency ?? "";
  const canAdd =
    !!workspace &&
    !!group &&
    !!people.data &&
    whyCantAddExpense(workspace, group, people.data.participants, myId) === null;

  return (
    <Screen>
      <Stack.Screen options={{ title: group?.name ?? "Group" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {workspace && group ? (
          <>
            <View style={styles.header}>
              <View style={styles.name}>
                <Picture name={group.name} id={group.image_id} kind="group" size={48} />
                <Text style={styles.title}>{group.name}</Text>
              </View>
              {group.description ? <Text style={styles.muted}>{group.description}</Text> : null}
              {group.status === "archived" ? (
                <Text style={styles.archived}>Archived: read only</Text>
              ) : null}
            </View>
            <Notice message={notice && notice.kind !== "leave" ? notice.message : null} />
            {restorable ? (
              <Button
                title="Restore group"
                onPress={() =>
                  run("restore", () => restoreGroup(workspaceId, groupId).then(() => {}), query.reload)
                }
                busy={busy === "restore"}
                disabled={busy !== null}
              />
            ) : null}
            <Button
              title="Settle up"
              variant="secondary"
              onPress={() =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/settle",
                  params: { workspaceId: workspace.id, groupId: group.id },
                })
              }
            />
            <Button
              title="Activity"
              variant="secondary"
              onPress={() =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/groups/[groupId]/activity",
                  params: { workspaceId: workspace.id, groupId: group.id },
                })
              }
            />
            {guest ? null : (
              <>
                <Button
                  title="Report"
                  variant="secondary"
                  onPress={() =>
                    router.push({
                      pathname: "/workspaces/[workspaceId]/groups/[groupId]/report",
                      params: { workspaceId: workspace.id, groupId: group.id },
                    })
                  }
                />
                <Button
                  title="Recurring"
                  variant="secondary"
                  onPress={() =>
                    router.push({
                      pathname: "/workspaces/[workspaceId]/groups/[groupId]/recurring",
                      params: { workspaceId: workspace.id, groupId: group.id },
                    })
                  }
                />
              </>
            )}
            <GroupExpenses
              workspaceId={workspaceId}
              groupId={groupId}
              onAdd={
                canAdd
                  ? () =>
                      router.push({
                        pathname: "/workspaces/[workspaceId]/groups/[groupId]/expenses/new",
                        params: { workspaceId: workspace.id, groupId: group.id },
                      })
                  : undefined
              }
              onOpen={(expense) =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/groups/[groupId]/expenses/[expenseId]",
                  params: { workspaceId: workspace.id, groupId: group.id, expenseId: expense.id },
                })
              }
            />
            <Loadable
              loading={people.loading}
              error={people.error}
              hasData={people.data !== undefined}
              onRetry={people.reload}
            >
              {people.data ? (
                <>
                  <Text style={styles.heading} accessibilityRole="header">
                    Balances
                  </Text>
                  {people.data.balances.items.length === 0 ? (
                    <Text style={styles.muted}>No expenses yet, so everyone is settled up.</Text>
                  ) : (
                    <View style={styles.list}>
                      {people.data.balances.items.map((balance) => (
                        <Row
                          key={balance.user_id}
                          title={
                            balance.user_id === myId
                              ? "You"
                              : (balance.display_name ?? "Former participant")
                          }
                          detail={balanceText(balance, currency)}
                        />
                      ))}
                    </View>
                  )}
                  <Text style={styles.heading} accessibilityRole="header">
                    People
                  </Text>
                  <View style={styles.list}>
                    {people.data.participants.map((participant) => {
                      const isMe = participant.user_id === myId;
                      const removable = mayRemove(participant) && busy === null;
                      return (
                        <Row
                          key={participant.user_id}
                          leading={
                            <Picture
                              name={participant.display_name}
                              id={participant.avatar_id}
                              kind="person"
                            />
                          }
                          title={
                            isMe ? `${participant.display_name} (you)` : participant.display_name
                          }
                          detail={
                            busy === participant.user_id
                              ? "Removing…"
                              : GROUP_ROLE_LABELS[participant.role]
                          }
                          onPress={removable ? () => confirmRemove(participant) : undefined}
                          accessibilityHint={removable ? "Removes them from the group" : undefined}
                        />
                      );
                    })}
                  </View>
                  {manageable ? (
                    <Text style={styles.muted}>Tap someone to remove them from the group.</Text>
                  ) : null}
                </>
              ) : null}
            </Loadable>
            <GroupPayments workspaceId={workspaceId} groupId={groupId} myId={myId} />
            {manageable ? (
              <Button
                title="Add people"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/groups/[groupId]/add-people",
                    params: { workspaceId: workspace.id, groupId: group.id },
                  })
                }
              />
            ) : null}
            {manageable ? (
              <Button
                title="Group settings"
                variant="secondary"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/groups/[groupId]/settings",
                    params: { workspaceId: workspace.id, groupId: group.id },
                  })
                }
              />
            ) : null}
            {writable ? (
              <View style={styles.danger}>
                {/* Leaving is at the end of a long screen: say why it failed here. */}
                <Notice message={notice?.kind === "leave" ? notice.message : null} />
                <Button
                  title="Leave group"
                  variant="danger"
                  onPress={confirmLeave}
                  busy={busy === "leave"}
                  disabled={busy !== null || lastManager}
                />
                {lastManager ? (
                  <Text style={styles.muted}>
                    {
                      "You're the only manager, so you can't leave yet. Another manager is needed first: add a workspace Owner or Admin to the group."
                    }
                  </Text>
                ) : null}
              </View>
            ) : null}
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

/** Items of later pages, kept with the first page they follow. */
type MorePages = {
  first: CursorPage<ExpenseSummary>;
  items: ExpenseSummary[];
  next: string | null;
};

/**
 * The group's expenses, newest first, a page at a time. They load on their own,
 * so a failure here keeps the rest of the group shown.
 */
function GroupExpenses({
  workspaceId,
  groupId,
  onOpen,
  onAdd,
}: {
  workspaceId: string;
  groupId: string;
  onOpen: (expense: ExpenseSummary) => void;
  /** Given only when the signed-in person can add an expense here. */
  onAdd?: () => void;
}) {
  const styles = useStyles();
  // How many rows "Load more" has brought in, so coming back to the screen
  // reloads them in one request (up to the API's largest page) instead of
  // dropping them.
  const loaded = useRef({ key: "", count: EXPENSE_PAGE_LIMIT });
  const key = `${workspaceId}/${groupId}`;
  const load = useCallback(
    (signal: AbortSignal) => {
      const limit = loaded.current.key === key ? loaded.current.count : EXPENSE_PAGE_LIMIT;
      return listGroupExpenses(workspaceId, groupId, signal, null, limit);
    },
    [workspaceId, groupId, key],
  );
  const query = useQuery(load);
  const [more, setMore] = useState<MorePages | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const moreRequest = useRef<AbortController | null>(null);

  // A "Load more" still running when the screen leaves is cancelled.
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
  // Pages loaded after an earlier first page are dropped when it reloads.
  const extra = first && more?.first === first ? more : null;
  const next = extra ? extra.next : (first?.next_cursor ?? null);
  const items: ExpenseSummary[] = [];
  const seen = new Set<string>();
  // Never show one twice, whatever the pages hold.
  for (const expense of [...(first?.data ?? []), ...(extra?.items ?? [])]) {
    if (seen.has(expense.id)) continue;
    seen.add(expense.id);
    items.push(expense);
  }

  async function loadMore() {
    if (inFlight.current || !first || next === null) return;
    const cursor = next;
    const controller = new AbortController();
    moreRequest.current = controller;
    inFlight.current = true;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await listGroupExpenses(workspaceId, groupId, controller.signal, cursor);
      if (controller.signal.aborted) return;
      loaded.current = {
        key,
        count: Math.min(
          EXPENSE_PAGE_MAX,
          Math.max(EXPENSE_PAGE_LIMIT, items.length + page.data.length),
        ),
      };
      setMore({ first, items: [...(extra?.items ?? []), ...page.data], next: page.next_cursor });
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
    <>
      <Text style={styles.heading} accessibilityRole="header">
        Expenses
      </Text>
      {onAdd ? <Button title="Add expense" onPress={onAdd} /> : null}
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={first !== undefined}
        onRetry={query.reload}
      >
        {first && items.length === 0 ? (
          <Text style={styles.muted}>No expenses in this group yet.</Text>
        ) : null}
        {items.length > 0 ? (
          <View style={styles.list}>
            {items.map((expense) => (
              <Row
                key={expense.id}
                title={expense.title}
                subtitle={`${formatDay(expense.expense_date)} · ${myNetText(expense)}`}
                detail={formatAmount(expense.amount.amount, expense.amount.currency)}
                onPress={() => onOpen(expense)}
                accessibilityHint="Opens the expense"
              />
            ))}
          </View>
        ) : null}
        <Notice message={moreError} />
        {next !== null ? (
          <Button
            title="Load more"
            variant="secondary"
            onPress={loadMore}
            busy={loadingMore}
          />
        ) : null}
      </Loadable>
    </>
  );
}

/**
 * The group's latest payments: who paid whom, how and where each stands. They
 * load on their own, so a failure here keeps the rest of the group shown.
 */
function GroupPayments({
  workspaceId,
  groupId,
  myId,
}: {
  workspaceId: string;
  groupId: string;
  myId: string | null;
}) {
  const styles = useStyles();
  const router = useRouter();
  const load = useCallback(
    (signal: AbortSignal) => listSettlementsPage(workspaceId, { group_id: groupId }, signal),
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const payments = (query.data?.data ?? []).filter((payment) => payment.group_id === groupId);
  const nameOf = (person: PersonRef) =>
    person.id === myId ? "You" : (person.display_name ?? "Former participant");

  return (
    <>
      <Text style={styles.heading} accessibilityRole="header">
        Payments
      </Text>
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {query.data && payments.length === 0 ? (
          <Text style={styles.muted}>No payments recorded in this group yet.</Text>
        ) : null}
        {payments.length > 0 ? (
          <View style={styles.list}>
            {payments.map((payment) => {
              const status = STATUS_LABELS[payment.status] ?? "Unknown";
              const amount = formatAmount(payment.amount.amount, payment.amount.currency);
              return (
                <Row
                  key={payment.id}
                  title={`${nameOf(payment.payer)} → ${nameOf(payment.recipient)}`}
                  subtitle={`${METHOD_LABELS[payment.method] ?? "Other"} · ${status} · ${formatMoment(payment.created_at)}`}
                  detail={amount}
                  // The arrow reads badly aloud.
                  accessibilityLabel={`${nameOf(payment.payer)} paid ${payment.recipient.id === myId ? "you" : nameOf(payment.recipient)}, ${amount}, ${status}`}
                  accessibilityHint="Opens the payment"
                  onPress={() =>
                    router.push({
                      pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
                      params: { workspaceId, settlementId: payment.id },
                    })
                  }
                />
              );
            })}
          </View>
        ) : null}
        {query.data?.next_cursor != null ? (
          <Text style={styles.muted}>Showing the latest payments.</Text>
        ) : null}
      </Loadable>
    </>
  );
}

const useStyles = makeStyles((colors) => ({
  header: { gap: space.xs },
  name: { flexDirection: "row", alignItems: "center", gap: 12 },
  title: { flex: 1, fontSize: 24, fontWeight: "700", color: colors.text },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  muted: { fontSize: 15, color: colors.muted },
  archived: { fontSize: 14, color: colors.danger },
  list: { gap: space.xs },
  danger: { marginTop: space.lg, gap: space.xs },
}));
