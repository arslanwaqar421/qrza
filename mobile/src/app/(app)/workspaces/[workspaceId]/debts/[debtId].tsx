import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, StyleSheet, Text, View } from "react-native";

import { type DebtDetail, getDebt, writeOffDebt } from "../../../../../api/debts";
import { AbortedError, ApiError, messageFor, SignedOutError } from "../../../../../api/errors";
import { getGroup } from "../../../../../api/groups";
import { METHOD_LABELS, STATUS_LABELS, type SettlementMethod } from "../../../../../api/settlements";
import { getWorkspace } from "../../../../../api/workspaces";
import { useSession } from "../../../../../auth/useSession";
import { formatMoment } from "../../../../../data/dates";
import {
  DEBT_STATUS_LABELS,
  debtHeadline,
  entryLabel,
  writeOffState,
} from "../../../../../data/debtDetail";
import { formatAmount } from "../../../../../data/money";
import { payableUnits, whyCantPay } from "../../../../../data/settleUp";
import { useQuery } from "../../../../../data/useQuery";
import { Button } from "../../../../../ui/Button";
import { Loadable } from "../../../../../ui/Loadable";
import { Notice } from "../../../../../ui/Notice";
import { Row } from "../../../../../ui/Row";
import { Screen } from "../../../../../ui/Screen";
import { colors, space } from "../../../../../ui/theme";

/** Refusals after which the debt is read again, since it has changed or gone. */
const RELOAD_ON = new Set(["debt_not_found", "debt_not_open", "pending_settlements_exist"]);

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

/** A signed amount from the ledger ("-50.00") with its sign kept in front of the currency. */
function signedAmount(amount: string, currency: string): string {
  return amount.startsWith("-")
    ? `− ${formatAmount(amount.slice(1), currency)}`
    : `+ ${formatAmount(amount, currency)}`;
}

/**
 * One debt: who owes whom, how much is left, every change to it and the
 * payments against it. The workspace Owner can write it off from here.
 */
export default function DebtScreen() {
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", debtId = "" } = useLocalSearchParams<{
    workspaceId: string;
    debtId: string;
  }>();

  const load = useCallback(
    async (signal: AbortSignal) => {
      const [workspace, debt] = await Promise.all([
        getWorkspace(workspaceId, signal),
        getDebt(workspaceId, debtId, signal),
      ]);
      // The group gives its name and whether it's archived. One that can't be
      // read is left to the server, which refuses a change there anyway.
      const group = await getGroup(workspaceId, debt.group_id, signal).catch((error: unknown) => {
        if (error instanceof AbortedError || error instanceof SignedOutError) throw error;
        return null;
      });
      return { workspace, debt, group };
    },
    [workspaceId, debtId],
  );
  const query = useQuery(load);
  const data = query.data;

  // The answer to a write-off is the debt as it stands now: shown until the
  // next load replaces what it was based on.
  const [written, setWritten] = useState<{ base: unknown; debt: DebtDetail } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const confirming = useRef(false);

  const debt = written !== null && written.base === data ? written.debt : data?.debt;
  const currency = debt?.outstanding.currency ?? "";
  const writeOff =
    data && debt ? writeOffState(data.workspace, debt, myId, data.group) : { kind: "hidden" as const };
  const canPay =
    !!data && !!debt && whyCantPay(data.workspace, debt, myId, payableUnits(debt), data.group) === null;

  async function doWriteOff() {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      const after = await writeOffDebt(workspaceId, debtId);
      setWritten({ base: data, debt: after });
      announce("Debt written off");
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      announce(message);
      if (error instanceof ApiError && RELOAD_ON.has(error.code)) {
        query.reload();
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  function askWriteOff() {
    if (!debt || confirming.current || inFlight.current) return;
    confirming.current = true;
    const closed = () => {
      confirming.current = false;
    };
    const amount = formatAmount(debt.outstanding.amount, currency);
    const debtor = debt.debtor.display_name ?? "The former member";
    const creditor = debt.creditor.id === myId ? "you" : (debt.creditor.display_name ?? "the former member");
    Alert.alert(
      `Write off ${amount}?`,
      `${debtor} will no longer owe ${creditor} ${amount} for ${debt.expense_title ?? "this expense"}. Nothing is paid, and this can't be undone.`,
      [
        { text: "Keep the debt", style: "cancel", onPress: closed },
        {
          text: "Write off",
          style: "destructive",
          onPress: () => {
            closed();
            void doWriteOff();
          },
        },
      ],
      { cancelable: true, onDismiss: closed },
    );
  }

  function openPayment(settlementId: string) {
    router.push({
      pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
      params: { workspaceId, settlementId },
    });
  }

  return (
    <Screen>
      <Stack.Screen options={{ title: "Debt" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={query.reload}
      >
        {data && debt ? (
          <>
            <View style={styles.header}>
              <Text style={styles.title}>{debtHeadline(debt, myId)}</Text>
              <Text style={styles.muted}>
                {[debt.expense_title ?? "Expense", data.group?.name].filter(Boolean).join(" · ")}
              </Text>
            </View>
            <Notice message={notice} />

            <View style={styles.list}>
              <Row title="Still owed" detail={formatAmount(debt.outstanding.amount, currency)} />
              <Row title="Status" detail={DEBT_STATUS_LABELS[debt.status] ?? "Unknown"} />
              <Row
                title="Original amount"
                detail={formatAmount(debt.original.amount, debt.original.currency)}
              />
              {debt.current.amount !== debt.original.amount ? (
                <Row
                  title="After edits"
                  detail={formatAmount(debt.current.amount, debt.current.currency)}
                />
              ) : null}
              <Row title="Created" detail={formatMoment(debt.created_at)} />
              {debt.settled_at ? <Row title="Closed" detail={formatMoment(debt.settled_at)} /> : null}
            </View>

            {canPay ? (
              <Button
                title="Record payment"
                variant="secondary"
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]/settle/pay/[debtId]",
                    params: { workspaceId, debtId: debt.id },
                  })
                }
                disabled={busy}
              />
            ) : null}
            <Button
              title="Open expense"
              variant="secondary"
              onPress={() =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/groups/[groupId]/expenses/[expenseId]",
                  params: { workspaceId, groupId: debt.group_id, expenseId: debt.expense_id },
                })
              }
              disabled={busy}
            />

            <Text style={styles.heading} accessibilityRole="header">
              Payments
            </Text>
            {debt.settlements.length === 0 ? (
              <Text style={styles.muted}>No payments recorded against this debt.</Text>
            ) : (
              <View style={styles.list}>
                {debt.settlements.map((payment) => (
                  <Row
                    key={payment.id}
                    title={formatAmount(payment.amount, currency)}
                    subtitle={`${METHOD_LABELS[payment.method as SettlementMethod] ?? "Other"} · ${formatMoment(payment.created_at)}`}
                    detail={STATUS_LABELS[payment.status as keyof typeof STATUS_LABELS] ?? "Unknown"}
                    onPress={() => openPayment(payment.id)}
                    accessibilityHint="Opens the payment"
                  />
                ))}
              </View>
            )}

            <Text style={styles.heading} accessibilityRole="header">
              History
            </Text>
            <View style={styles.list}>
              {debt.entries.map((entry, index) => (
                <Row
                  key={`${entry.created_at}-${index}`}
                  title={entryLabel(entry)}
                  subtitle={`${formatMoment(entry.created_at)} · Left: ${formatAmount(entry.outstanding_after, currency)}`}
                  detail={signedAmount(entry.amount, currency)}
                  onPress={entry.settlement_id ? () => openPayment(entry.settlement_id!) : undefined}
                  accessibilityHint={entry.settlement_id ? "Opens the payment" : undefined}
                />
              ))}
            </View>

            {writeOff.kind !== "hidden" ? (
              <View style={styles.danger}>
                <Text style={styles.heading} accessibilityRole="header">
                  Write off
                </Text>
                <Text style={styles.muted}>
                  {"As the workspace Owner you can close this debt without a payment, for example so someone can leave a group."}
                </Text>
                {writeOff.kind === "blocked" ? (
                  <Text style={styles.muted}>{writeOff.reason}</Text>
                ) : (
                  <Button
                    title="Write off debt"
                    variant="danger"
                    onPress={askWriteOff}
                    busy={busy}
                    disabled={busy}
                  />
                )}
              </View>
            ) : null}
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: { gap: space.xs },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
  danger: { marginTop: space.lg, gap: space.xs },
});
