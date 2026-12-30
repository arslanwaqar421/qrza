import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { type ReactNode, useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Pressable, Text, View } from "react-native";

import { listMyOpenDebts } from "../../../../../../api/debts";
import { messageFor } from "../../../../../../api/errors";
import { whyCantAddExpense } from "../../../../../../api/expenses";
import {
  canManageGroup,
  canRestoreGroup,
  loadGroupWithWorkspace,
  restoreGroup,
} from "../../../../../../api/groups";
import {
  groupBalances,
  leaveGroup,
  listParticipants,
  type Participant,
  removeParticipant,
} from "../../../../../../api/participants";
import { isGuest } from "../../../../../../api/sharedGroups";
import { useSession } from "../../../../../../auth/useSession";
import { netsFromDebts } from "../../../../../../data/settleUp";
import { useQuery } from "../../../../../../data/useQuery";
import { Button } from "../../../../../../ui/Button";
import { GroupExpenses } from "../../../../../../ui/GroupExpenses";
import { GroupPayments } from "../../../../../../ui/GroupPayments";
import { GroupPeople } from "../../../../../../ui/GroupPeople";
import { GroupStanding, largestFirst } from "../../../../../../ui/GroupStanding";
import { Icon } from "../../../../../../ui/Icon";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { Picture } from "../../../../../../ui/Picture";
import { Screen } from "../../../../../../ui/Screen";
import { Sheet, SheetAction } from "../../../../../../ui/Sheet";
import { TabBar } from "../../../../../../ui/TabBar";
import { Tabs } from "../../../../../../ui/Tabs";
import { makeStyles, radius, space, tonesFor, useColors } from "../../../../../../ui/theme";

const LISTS = ["Expenses", "Payments", "People"] as const;
type List = (typeof LISTS)[number];

const ONLY_MANAGER =
  "You're the only manager, so you can't leave yet. Another manager is needed first: add a workspace Owner or Admin to the group.";

/** One group: where the person stands in it and with whom, then what happened. */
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
  // Who they stand with. Without it Settle up still leads to every debt.
  const loadDebts = useCallback(
    (signal: AbortSignal) => listMyOpenDebts(workspaceId, signal, { group_id: groupId }),
    [workspaceId, groupId],
  );
  const debts = useQuery(loadDebts);

  const [list, setList] = useState<List>("Expenses");
  const [seenPayments, setSeenPayments] = useState(false);
  const [pickedId, setPickedId] = useState<string | null>(null);
  const [options, setOptions] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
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

  const participants = people.data?.participants ?? [];
  const currency = people.data?.balances.currency ?? workspace?.base_currency ?? "";
  const myNet = people.data?.balances.items.find((item) => item.user_id === myId)?.net ?? "0.00";
  const nets = myId && debts.data ? largestFirst(netsFromDebts(debts.data, myId), currency) : [];
  const picked = nets.find((item) => item.person.id === pickedId) ?? null;
  const tones = tonesFor(
    [...new Set([...nets.map((item) => item.person.id), ...participants.map((p) => p.user_id)])],
    myId,
  );
  const canAdd =
    !!workspace &&
    !!group &&
    !!people.data &&
    whyCantAddExpense(workspace, group, participants, myId) === null;

  const params = { workspaceId, groupId };
  type Page = "activity" | "report" | "recurring" | "add-people" | "settings" | "expenses/new";
  const open = (page: Page) => {
    setOptions(false);
    router.push({ pathname: `/workspaces/[workspaceId]/groups/[groupId]/${page}`, params });
  };

  function reload() {
    query.reload();
    people.reload();
    debts.reload();
  }

  async function run(kind: string, action: () => Promise<unknown>, after: () => void) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(kind);
    setNotice(null);
    try {
      await action();
      after();
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  function settle() {
    const between = (debts.data ?? []).filter(
      (debt) => picked && [debt.debtor.id, debt.creditor.id].includes(picked.person.id),
    );
    if (between.length === 1 && writable) {
      router.push({
        pathname: "/workspaces/[workspaceId]/settle/pay/[debtId]",
        params: { workspaceId, debtId: between[0].id },
      });
      return;
    }
    if (picked && writable) {
      router.push({
        pathname: "/workspaces/[workspaceId]/settle/person/[personId]",
        params: { ...params, personId: picked.person.id },
      });
      return;
    }
    router.push({
      pathname: "/workspaces/[workspaceId]/settle",
      params: picked ? { ...params, personId: picked.person.id } : params,
    });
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
              reload,
            ),
        },
      ],
    );
  }

  function confirmLeave() {
    if (!group) return;
    const leave = () => {
      setOptions(false);
      return run(
        "leave",
        () => leaveGroup(workspaceId, groupId),
        () =>
          guest
            ? router.dismissTo("/")
            : router.dismissTo({ pathname: "/workspaces/[workspaceId]", params: { workspaceId } }),
      );
    };
    // The options stay open under the question: iOS drops a question asked while they close.
    Alert.alert(
      `Leave ${group.name}?`,
      "You stop seeing this group. Your open balances here have to be settled or written off first. Someone who manages it can add you again.",
      [
        { text: "Cancel", style: "cancel" },
        { text: "Leave", style: "destructive", onPress: leave },
      ],
    );
  }

  return (
    <Screen
      tab
      onRefresh={reload}
      top={
        <GroupHeader
          name={group?.name ?? "Group"}
          imageId={group?.image_id}
          place={workspace && people.data ? placeText(participants.length, workspace.name) : ""}
          onOptions={workspace && group ? () => setOptions(true) : undefined}
        />
      }
      bottom={
        <TabBar
          active="groups"
          onOpen={(href) => router.dismissTo(href)}
          onAdd={canAdd ? () => open("expenses/new") : undefined}
        />
      }
    >
      <Stack.Screen options={{ title: group?.name ?? "Group", headerShown: false }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={reload}
      >
        {workspace && group ? (
          <>
            <Notice message={notice} />
            {writable ? null : (
              <View style={styles.archived}>
                <Text style={styles.strong}>Archived: read only</Text>
                {restorable ? (
                  <Button
                    title="Restore group"
                    onPress={() =>
                      run("restore", () => restoreGroup(workspaceId, groupId), query.reload)
                    }
                    busy={busy === "restore"}
                    disabled={busy !== null}
                  />
                ) : null}
              </View>
            )}
            <Loadable
              loading={people.loading}
              error={people.error}
              hasData={people.data !== undefined}
              onRetry={people.reload}
            >
              {participants.length === 1 && manageable && nets.length === 0 ? (
                <View style={styles.alone}>
                  <Text style={styles.muted}>
                    Add the people you share with, then split the first expense.
                  </Text>
                  <Button title="Add people" onPress={() => open("add-people")} />
                </View>
              ) : (
                <GroupStanding
                  net={myNet}
                  currency={currency}
                  people={nets}
                  tones={tones}
                  picked={picked}
                  mayPay={writable}
                  onPick={setPickedId}
                  onSettle={settle}
                  onMore={() => setList("People")}
                />
              )}
              {debts.error ? (
                <Button title="Settle up" variant="secondary" onPress={settle} />
              ) : null}
            </Loadable>
            {group.description ? <Text style={styles.muted}>{group.description}</Text> : null}
            <Tabs
              names={LISTS}
              value={list}
              onChange={(name) => {
                setList(name);
                if (name === "Payments") setSeenPayments(true);
              }}
            />
            {/* Kept when another list is shown, with the pages it has loaded. */}
            <Shown when={list === "Expenses"}>
              <GroupExpenses
                workspaceId={workspaceId}
                groupId={groupId}
                myId={myId}
                canAdd={canAdd}
              />
            </Shown>
            {seenPayments ? (
              <Shown when={list === "Payments"}>
                <GroupPayments workspaceId={workspaceId} groupId={groupId} myId={myId} />
              </Shown>
            ) : null}
            {list === "People" && people.data ? (
              <GroupPeople
                participants={participants}
                balances={people.data.balances}
                myId={myId}
                tones={tones}
                removing={busy}
                onRemove={(participant) =>
                  mayRemove(participant) && busy === null
                    ? () => confirmRemove(participant)
                    : undefined
                }
                onAdd={
                  manageable && participants.length > 1 ? () => open("add-people") : undefined
                }
              />
            ) : null}
            <Sheet title="Group options" open={options} onClose={() => setOptions(false)}>
              <SheetAction title="Activity" onPress={() => open("activity")} />
              {guest ? null : (
                <>
                  <SheetAction title="Report" onPress={() => open("report")} />
                  <SheetAction title="Recurring expenses" onPress={() => open("recurring")} />
                </>
              )}
              {manageable ? (
                <>
                  <SheetAction title="Add people" onPress={() => open("add-people")} />
                  <SheetAction title="Group settings" onPress={() => open("settings")} />
                </>
              ) : null}
              {writable ? (
                <SheetAction
                  title="Leave group"
                  danger
                  disabled={busy !== null || lastManager}
                  note={lastManager ? ONLY_MANAGER : undefined}
                  onPress={confirmLeave}
                />
              ) : null}
            </Sheet>
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

function placeText(count: number, workspace: string): string {
  return count === 1 ? `Just you in ${workspace}` : `${count} people in ${workspace}`;
}

function Shown({ when, children }: { when: boolean; children: ReactNode }) {
  const styles = useStyles();
  return <View style={when ? styles.list : styles.hidden}>{children}</View>;
}

function GroupHeader({
  name,
  imageId,
  place,
  onOptions,
}: {
  name: string;
  imageId?: string | null;
  place: string;
  onOptions?: () => void;
}) {
  const styles = useStyles();
  const colors = useColors();
  const router = useRouter();
  return (
    <View style={styles.header}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Back"
        onPress={() => (router.canGoBack() ? router.back() : router.replace("/"))}
        style={styles.icon}
      >
        <Icon name="back" color={colors.text} weight={2.2} />
      </Pressable>
      {imageId ? <Picture name={name} id={imageId} kind="group" size={40} /> : null}
      <View style={styles.names}>
        <Text style={styles.title} accessibilityRole="header" numberOfLines={1}>
          {name}
        </Text>
        <Text style={styles.place} numberOfLines={1}>
          {place}
        </Text>
      </View>
      {onOptions ? (
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Group options"
          onPress={onOptions}
          style={styles.icon}
        >
          <Icon name="more" color={colors.text} weight={2.4} />
        </Pressable>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  header: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 12 },
  icon: { width: 44, height: 44, alignItems: "center", justifyContent: "center" },
  names: { flex: 1 },
  title: { fontSize: 22, fontWeight: "600", color: colors.text },
  place: { fontSize: 14, color: colors.muted },
  strong: { fontSize: 15, fontWeight: "700", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  alone: { gap: 12 },
  archived: {
    gap: 12,
    padding: space.md,
    borderRadius: radius.lg,
    backgroundColor: colors.surface,
  },
  list: { gap: 12 },
  hidden: { display: "none" },
}));
