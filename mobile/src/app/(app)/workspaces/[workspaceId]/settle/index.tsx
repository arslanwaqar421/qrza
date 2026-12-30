import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { type DebtView, isPayable, listMyOpenDebts, myBalances } from "../../../../../api/debts";
import { messageFor } from "../../../../../api/errors";
import type { PersonRef } from "../../../../../api/expenses";
import { listGroupNames } from "../../../../../api/groups";
import {
  answerSettlements,
  listSettlements,
  METHOD_LABELS,
  NOTE_MAX,
  type Settlement,
} from "../../../../../api/settlements";
import { getGroupWorkspace } from "../../../../../api/sharedGroups";
import { useSession } from "../../../../../auth/useSession";
import { formatMoment } from "../../../../../data/dates";
import { direction, formatAmount } from "../../../../../data/money";
import {
  confirmError,
  GROUP_ARCHIVED_PAYMENTS,
  netsFromDebts,
  netWithText,
  rejectNoteError,
} from "../../../../../data/settleUp";
import { cleanMultiline } from "../../../../../data/textRules";
import { billsBetween, totalOf, type Together, together } from "../../../../../data/together";
import { useQuery } from "../../../../../data/useQuery";
import { Button } from "../../../../../ui/Button";
import { Loadable } from "../../../../../ui/Loadable";
import { Notice } from "../../../../../ui/Notice";
import { Picture } from "../../../../../ui/Picture";
import type { Tone } from "../../../../../ui/MoneyRow";
import { Fact, Row } from "../../../../../ui/Row";
import { TextButton } from "../../../../../ui/TextButton";
import { Screen } from "../../../../../ui/Screen";
import { TextField } from "../../../../../ui/TextField";
import { makeStyles, space } from "../../../../../ui/theme";

const nameOf = (person: PersonRef) => person.display_name ?? "Former member";

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

/** Payments recorded together by one person, shown and answered as one. */
type Payment = Together<Settlement>;

const idsOf = (payment: Payment) => payment.items.map((settlement) => settlement.id);

/** How many bills a payment covers, how it was made, when, and its note. */
function paymentLine({ items }: Payment): string {
  const [settlement] = items;
  const parts = [METHOD_LABELS[settlement.method] ?? "Other", formatMoment(settlement.created_at)];
  if (items.length > 1) parts.unshift(`${items.length} bills`);
  if (settlement.note) parts.push(settlement.note);
  return parts.join(" · ");
}

/** A debt still to pay: open or partly paid, with something outstanding. */
function stillOwed(debt: DebtView): boolean {
  return isPayable(debt) && direction(debt.outstanding.amount) === "owed";
}

/**
 * Settle up in a workspace, or in one group when opened from it: who you owe
 * and who owes you, the open debts with each person, and payments waiting for
 * an answer.
 */
/** Someone settled up, or a balance that can't be read, points neither way. */
function toneOf(net: string): Tone | undefined {
  const way = direction(net);
  return way === "owed" ? "owed" : way === "owes" ? "owe" : undefined;
}

export default function SettleUp() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const params = useLocalSearchParams<{
    workspaceId: string;
    groupId?: string;
    personId?: string;
  }>();
  const workspaceId = params.workspaceId ?? "";
  const groupId = params.groupId || undefined;

  const loadWorkspace = useCallback(
    (signal: AbortSignal) => getGroupWorkspace(workspaceId, signal),
    [workspaceId],
  );
  const query = useQuery(loadWorkspace);
  const workspace = query.data;

  // Each part loads on its own, so a failure in one keeps the others shown.
  // In one group, nets come from that group's debts; otherwise from the
  // balances across groups.
  const loadBalances = useCallback(
    async (signal: AbortSignal) => (groupId ? null : myBalances(workspaceId, signal)),
    [workspaceId, groupId],
  );
  const balances = useQuery(loadBalances);
  const loadDebts = useCallback(
    async (signal: AbortSignal) => {
      const [debts, groups] = await Promise.all([
        listMyOpenDebts(workspaceId, signal, groupId ? { group_id: groupId } : {}),
        listGroupNames(workspaceId, signal),
      ]);
      return {
        debts: debts.filter((debt) => stillOwed(debt) && (!groupId || debt.group_id === groupId)),
        groups,
      };
    },
    [workspaceId, groupId],
  );
  const debts = useQuery(loadDebts);
  const loadPending = useCallback(
    (signal: AbortSignal) =>
      listSettlements(workspaceId, signal, { status: "pending", group_id: groupId }),
    [workspaceId, groupId],
  );
  const pending = useQuery(loadPending);

  const [selected, setSelected] = useState<string | null>(params.personId || null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [rejecting, setRejecting] = useState<{ id: string; note: string; error?: string } | null>(
    null,
  );
  const inFlight = useRef(false);
  // A confirmation is open, so another press opens no second one.
  const confirming = useRef(false);

  const canAct = workspace?.status === "active";
  const group = groupId ? debts.data?.groups.find((item) => item.id === groupId) : undefined;
  const groupNames = new Map((debts.data?.groups ?? []).map((item) => [item.id, item.name]));
  // Nothing is paid or answered in an archived group. A group not loaded (yet)
  // is left to the server.
  const archivedGroups = new Set(
    (debts.data?.groups ?? []).filter((item) => item.status !== "active").map((item) => item.id),
  );

  const waiting = (pending.data ?? []).filter(
    (settlement) =>
      settlement.status === "pending" && (!groupId || settlement.group_id === groupId),
  );
  const forMe = together(
    waiting.filter((settlement) => settlement.recipient.id === myId),
    (settlement) => settlement.payer.id,
  );
  const forThem = together(
    waiting.filter(
      (settlement) => settlement.recorded_by === myId && settlement.recipient.id !== myId,
    ),
    (settlement) => settlement.recipient.id,
  );
  const inArchived = (payment: Payment) =>
    payment.items.some((settlement) => archivedGroups.has(settlement.group_id));

  const people = groupId
    ? myId && debts.data
      ? netsFromDebts(debts.data.debts, myId)
      : undefined
    : balances.data?.people;
  const peopleQuery = groupId ? debts : balances;
  const currency = balances.data?.currency ?? workspace?.base_currency ?? "";

  const selectedPerson = people?.find((item) => item.person.id === selected)?.person;
  const withSelected = (debts.data?.debts ?? []).filter(
    (debt) =>
      selected !== null &&
      ((debt.debtor.id === myId && debt.creditor.id === selected) ||
        (debt.creditor.id === myId && debt.debtor.id === selected)),
  );
  // One button for all of it, once there is more than one bill to pay either way.
  const between =
    myId !== null && selected !== null
      ? billsBetween(
          withSelected.filter((debt) => !archivedGroups.has(debt.group_id)),
          pending.data ?? [],
          myId,
          selected,
        )
      : null;
  const severalBills =
    canAct && !!between && Math.max(between.iOwe.length, between.theyOwe.length) > 1;
  const iPay = !!between && totalOf(between.iOwe) >= totalOf(between.theyOwe);
  const byGroup = new Map<string, DebtView[]>();
  for (const debt of withSelected) {
    byGroup.set(debt.group_id, [...(byGroup.get(debt.group_id) ?? []), debt]);
  }

  function reloadAll() {
    balances.reload();
    debts.reload();
    pending.reload();
  }

  async function run(
    kind: string,
    action: () => Promise<unknown>,
    success: string,
    explain: (error: unknown) => string = messageFor,
  ) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(kind);
    setNotice(null);
    try {
      await action();
      setRejecting(null);
      announce(success);
    } catch (error) {
      const message = explain(error);
      setNotice(message);
      announce(message);
    } finally {
      inFlight.current = false;
      setBusy(null);
      // Whatever happened, show the payments and debts as they are now.
      reloadAll();
    }
  }

  function ask(title: string, message: string, keep: string, act: string, onAct: () => void) {
    if (confirming.current || inFlight.current) return;
    confirming.current = true;
    const closed = () => {
      confirming.current = false;
    };
    Alert.alert(
      title,
      message,
      [
        { text: keep, style: "cancel", onPress: closed },
        {
          text: act,
          style: "destructive",
          onPress: () => {
            closed();
            onAct();
          },
        },
      ],
      { cancelable: true, onDismiss: closed },
    );
  }

  function askConfirm(payment: Payment) {
    const [settlement] = payment.items;
    const amount = formatAmount(payment.amount.amount, payment.amount.currency);
    const falls = payment.items.length > 1 ? "the debts go down" : "the debt goes down";
    ask(
      "Confirm this payment?",
      `${nameOf(settlement.payer)} says they paid you ${amount}. Confirm only if the money arrived: ${falls}.`,
      "Not yet",
      "Confirm",
      () =>
        void run(
          settlement.id,
          () => answerSettlements(workspaceId, idsOf(payment), "confirm"),
          "Payment confirmed",
          confirmError,
        ),
    );
  }

  function askReject(payment: Payment) {
    if (!rejecting) return;
    const problem = rejectNoteError(rejecting.note);
    if (problem) {
      setRejecting({ ...rejecting, error: problem });
      announce(problem);
      return;
    }
    const { id, note } = rejecting;
    ask(
      "Reject this payment?",
      "Say the money didn't arrive. What they owe stays as it was.",
      "Back",
      "Reject",
      () =>
        void run(
          id,
          () =>
            answerSettlements(
              workspaceId,
              idsOf(payment),
              "reject",
              cleanMultiline(note) || null,
            ),
          "Payment rejected",
        ),
    );
  }

  function askCancel(payment: Payment) {
    const [settlement] = payment.items;
    const amount = formatAmount(payment.amount.amount, payment.amount.currency);
    ask(
      "Cancel this payment?",
      `Your payment of ${amount} to ${nameOf(settlement.recipient)} is withdrawn, and what you owe stays as it was.`,
      "Keep it",
      "Cancel payment",
      () =>
        void run(
          settlement.id,
          () => answerSettlements(workspaceId, idsOf(payment), "cancel"),
          "Payment cancelled",
        ),
    );
  }

  function openDebt(debt: DebtView) {
    router.push({
      pathname: "/workspaces/[workspaceId]/debts/[debtId]",
      params: { workspaceId, debtId: debt.id },
    });
  }

  /** Every bill with them that can still be paid, on one screen. */
  function payAll(personId: string) {
    router.push({
      pathname: "/workspaces/[workspaceId]/settle/person/[personId]",
      params: { workspaceId, personId, ...(groupId ? { groupId } : {}) },
    });
  }

  function pay(debt: DebtView) {
    router.push({
      pathname: "/workspaces/[workspaceId]/settle/pay/[debtId]",
      params: { workspaceId, debtId: debt.id },
    });
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Settle up" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={workspace !== undefined}
        onRetry={query.reload}
      >
        {workspace ? (
          <>
            <View style={styles.header}>
              <Text style={styles.muted}>
                {groupId ? `In ${group?.name ?? "this group"}` : workspace.name}
              </Text>
              {workspace.status === "archived" || (group && group.status !== "active") ? (
                <Text style={styles.archived}>Archived: read only</Text>
              ) : null}
            </View>
            <Notice message={notice} />

            <Loadable
              loading={pending.loading}
              error={pending.error}
              hasData={pending.data !== undefined}
              onRetry={pending.reload}
            >
              {forMe.length > 0 ? (
                <>
                  <Text style={styles.heading} accessibilityRole="header">
                    Waiting for you
                  </Text>
                  {forMe.map((payment) => {
                    const [settlement] = payment.items;
                    return (
                      <View key={settlement.id} style={styles.item}>
                        <Row
                          title={`${nameOf(settlement.payer)} paid you`}
                          subtitle={paymentLine(payment)}
                          tone="none"
                          detail={formatAmount(payment.amount.amount, payment.amount.currency)}
                        />
                        {canAct && inArchived(payment) ? (
                          <Text style={styles.muted}>
                            {"This group is archived, so payments can't be answered."}
                          </Text>
                        ) : null}
                        {canAct && !inArchived(payment) && rejecting?.id === settlement.id ? (
                          <>
                            <TextField
                              label="Why reject it? (optional)"
                              value={rejecting.note}
                              onChangeText={(note) => setRejecting({ id: settlement.id, note })}
                              error={rejecting.error}
                              multiline
                              // maxLength counts UTF-16 units; the check counts characters.
                              maxLength={NOTE_MAX * 2}
                              editable={busy === null}
                              placeholder={`${nameOf(settlement.payer)} can read this.`}
                            />
                            <Button
                              title="Reject payment"
                              variant="danger"
                              onPress={() => askReject(payment)}
                              busy={busy === settlement.id}
                              disabled={busy !== null}
                            />
                            <Button
                              title="Back"
                              variant="secondary"
                              onPress={() => setRejecting(null)}
                              disabled={busy !== null}
                            />
                          </>
                        ) : null}
                        {canAct &&
                        !inArchived(payment) &&
                        rejecting?.id !== settlement.id ? (
                          <View style={styles.answers}>
                            <View style={styles.answer}>
                              <Button
                                title="Reject"
                                variant="danger"
                                onPress={() => setRejecting({ id: settlement.id, note: "" })}
                                disabled={busy !== null}
                              />
                            </View>
                            <View style={styles.answer}>
                              <Button
                                title="Confirm"
                                onPress={() => askConfirm(payment)}
                                busy={busy === settlement.id}
                                disabled={busy !== null}
                              />
                            </View>
                          </View>
                        ) : null}
                      </View>
                    );
                  })}
                </>
              ) : null}
              {forThem.length > 0 ? (
                <>
                  <Text style={styles.heading} accessibilityRole="header">
                    Waiting for them
                  </Text>
                  {forThem.map((payment) => {
                    const [settlement] = payment.items;
                    return (
                      <View key={settlement.id} style={styles.item}>
                        <Row
                          title={`You paid ${nameOf(settlement.recipient)}`}
                          subtitle={`Waiting for ${nameOf(settlement.recipient)} to confirm · ${paymentLine(payment)}`}
                          tone="none"
                          detail={formatAmount(payment.amount.amount, payment.amount.currency)}
                        />
                        {canAct && inArchived(payment) ? (
                          <Text style={styles.muted}>
                            {"This group is archived, so payments can't be cancelled."}
                          </Text>
                        ) : null}
                        {canAct && !inArchived(payment) ? (
                          <Button
                            title="Cancel payment"
                            variant="danger"
                            onPress={() => askCancel(payment)}
                            busy={busy === settlement.id}
                            disabled={busy !== null}
                          />
                        ) : null}
                      </View>
                    );
                  })}
                </>
              ) : null}
            </Loadable>

            <Text style={styles.heading} accessibilityRole="header">
              Balances
            </Text>
            <Loadable
              loading={peopleQuery.loading}
              error={peopleQuery.error}
              hasData={people !== undefined}
              onRetry={peopleQuery.reload}
            >
              {!groupId && balances.data ? (
                <View>
                  <Fact
                    label="Owed to you"
                    tone="owed"
                    value={formatAmount(balances.data.owed_to_me, currency)}
                  />
                  <Fact label="You owe" tone="owe" value={formatAmount(balances.data.i_owe, currency)} />
                </View>
              ) : null}
              {people && people.length === 0 ? (
                <Text style={styles.muted}>
                  {"You're settled up: nobody owes you and you don't owe anyone."}
                </Text>
              ) : null}
              {people && people.length > 0 ? (
                <>
                  <View>
                    {people.map((item) => (
                      <Row
                        key={item.person.id}
                        leading={
                          <Picture
                            name={item.person.display_name}
                            id={item.person.avatar_id}
                            kind="person"
                          />
                        }
                        title={nameOf(item.person)}
                        subtitle={netWithText(item.net, currency)}
                        tone={toneOf(item.net)}
                        onPress={() =>
                          setSelected((current) =>
                            current === item.person.id ? null : item.person.id,
                          )
                        }
                        accessibilityHint="Shows the open debts with them"
                        accessibilityState={{ expanded: selected === item.person.id }}
                      />
                    ))}
                  </View>
                  <Text style={styles.muted}>Tap someone to see the debts with them.</Text>
                </>
              ) : null}
            </Loadable>

            {selectedPerson ? (
              <>
                <Text style={styles.heading} accessibilityRole="header">
                  {`With ${nameOf(selectedPerson)}`}
                </Text>
                <Loadable
                  loading={debts.loading}
                  error={debts.error}
                  hasData={debts.data !== undefined}
                  onRetry={debts.reload}
                >
                  {debts.data && withSelected.length === 0 ? (
                    <Text style={styles.muted}>No open debts with them.</Text>
                  ) : null}
                  {severalBills ? (
                    <Button
                      title={
                        iPay
                          ? `Pay ${nameOf(selectedPerson)}`
                          : `Record money from ${nameOf(selectedPerson)}`
                      }
                      onPress={() => payAll(selectedPerson.id)}
                      disabled={busy !== null}
                    />
                  ) : null}
                  {[...byGroup.entries()].map(([id, list]) => (
                    <View key={id}>
                      <Text style={styles.subheading}>{groupNames.get(id) ?? "A group"}</Text>
                      {list.map((debt) => (
                        <View key={debt.id} style={styles.item}>
                          <Row
                            title={debt.expense_title ?? "Expense"}
                            subtitle={
                              debt.debtor.id === myId
                                ? `You owe ${nameOf(debt.creditor)}`
                                : `${nameOf(debt.debtor)} owes you`
                            }
                            tone={debt.debtor.id === myId ? "owe" : "owed"}
                            detail={formatAmount(
                              debt.outstanding.amount,
                              debt.outstanding.currency,
                            )}
                            onPress={() => openDebt(debt)}
                            accessibilityHint="Opens the debt and its history"
                          />
                          {canAct && archivedGroups.has(debt.group_id) ? (
                            <Text style={styles.muted}>{GROUP_ARCHIVED_PAYMENTS}</Text>
                          ) : null}
                          {canAct && !archivedGroups.has(debt.group_id) ? (
                            <TextButton
                              title={
                                !severalBills
                                  ? "Record payment"
                                  : debt.debtor.id === myId
                                    ? "Pay only this one"
                                    : "Record only this one"
                              }
                              onPress={() => pay(debt)}
                              disabled={busy !== null}
                            />
                          ) : null}
                        </View>
                      ))}
                    </View>
                  ))}
                </Loadable>
              </>
            ) : null}
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  header: { gap: space.xs },
  heading: { fontSize: 20, fontWeight: "700", color: colors.text, marginTop: space.md },
  subheading: { fontSize: 15, fontWeight: "600", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  archived: { fontSize: 14, color: colors.danger },
  item: { gap: space.sm },
  answers: { flexDirection: "row", gap: space.sm },
  answer: { flex: 1 },
}));
