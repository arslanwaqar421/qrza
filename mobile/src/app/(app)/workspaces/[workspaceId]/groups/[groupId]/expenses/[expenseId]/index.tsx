import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Alert, Text, View } from "react-native";

import { ApiError, messageFor } from "../../../../../../../../api/errors";
import {
  canAttachReceipt,
  canChange,
  canRemoveReceipt,
  type Debt,
  type Expense,
  getExpense,
  getExpenseHistory,
  GUESTS_CANT_CHANGE,
  isOpenDebt,
  REASON_MAX,
  REVISION_KIND_LABELS,
  reverseExpense,
  type SplitLine,
  SPLIT_METHOD_LABELS,
  whyCantEditExpense,
} from "../../../../../../../../api/expenses";
import { loadGroupWithWorkspace } from "../../../../../../../../api/groups";
import { listParticipants } from "../../../../../../../../api/participants";
import { isGuest } from "../../../../../../../../api/sharedGroups";
import { useSession } from "../../../../../../../../auth/useSession";
import { formatDay, formatMoment } from "../../../../../../../../data/dates";
import { myNetText } from "../../../../../../../../data/expenseText";
import { formatAmount } from "../../../../../../../../data/money";
import { cleanMultiline, reasonError } from "../../../../../../../../data/textRules";
import { pendingReceipts } from "../../../../../../../../data/pendingReceipts";
import { useQuery } from "../../../../../../../../data/useQuery";
import { Attachments } from "../../../../../../../../ui/Attachments";
import { Button } from "../../../../../../../../ui/Button";
import { ExpenseComments } from "../../../../../../../../ui/ExpenseComments";
import { Loadable } from "../../../../../../../../ui/Loadable";
import { Notice } from "../../../../../../../../ui/Notice";
import { Row } from "../../../../../../../../ui/Row";
import { Screen } from "../../../../../../../../ui/Screen";
import { TextField } from "../../../../../../../../ui/TextField";
import { makeStyles, radius, space } from "../../../../../../../../ui/theme";

/** What the split method took from this person, when it takes anything. */
function splitInput(line: SplitLine, currency: string): string | undefined {
  if (line.amount != null) return `Exact amount ${formatAmount(line.amount, currency)}`;
  if (line.percent != null) return `${line.percent}%`;
  if (line.shares != null) return `${line.shares} ${line.shares === "1" ? "share" : "shares"}`;
  return undefined;
}

export default function ExpenseScreen() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const {
    workspaceId = "",
    groupId = "",
    expenseId = "",
  } = useLocalSearchParams<{ workspaceId: string; groupId: string; expenseId: string }>();
  // Picked while adding the expense: it goes up now that there is one to put it on.
  const [receipt] = useState(() => pendingReceipts.take(expenseId));

  const load = useCallback(
    async (signal: AbortSignal) => {
      const [{ workspace, group }, expense, participants] = await Promise.all([
        loadGroupWithWorkspace(workspaceId, groupId, signal),
        getExpense(workspaceId, expenseId, signal),
        listParticipants(workspaceId, groupId, signal),
      ]);
      // An expense of another group isn't this group's to show, even if readable.
      if (expense.group_id !== groupId) throw new ApiError(404, "expense_not_found", null);
      return { workspace, group, expense, participants };
    },
    [workspaceId, groupId, expenseId],
  );
  const query = useQuery(load);

  // History loads on its own, so a failure there keeps the expense shown.
  const loadHistory = useCallback(
    (signal: AbortSignal) => getExpenseHistory(workspaceId, expenseId, signal),
    [workspaceId, expenseId],
  );
  const history = useQuery(loadHistory);

  const [step, setStep] = useState<"view" | "reason">("view");
  const [reason, setReason] = useState("");
  const [reasonProblem, setReasonProblem] = useState<string | undefined>(undefined);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshToken, setRefreshToken] = useState(0);
  const inFlight = useRef(false);
  // A confirmation is open, so another press of Continue opens no second one.
  const confirming = useRef(false);
  // The expense the reversal answered with, shown until the reload replaces
  // the data it was made from, so the old state never offers reversing again.
  const [reversed, setReversed] = useState<{ expense: Expense; base: unknown } | null>(null);

  const data = query.data;
  const expense = reversed && reversed.base === data ? reversed.expense : data?.expense;
  // What to offer; the server decides. Editing also needs the person in the
  // group, by the same rule the edit screen uses.
  const editable =
    !!data &&
    !!expense &&
    whyCantEditExpense(expense, myId, data.workspace, data.group, data.participants) === null;
  const reversible =
    !!data &&
    !!expense &&
    canChange(
      expense,
      myId,
      data.workspace.role,
      data.workspace.status === "active",
      data.group.status === "active",
    );

  // A guest who added the expense is told why there is no Edit here.
  const guestsOwn =
    !!data &&
    isGuest(data.workspace) &&
    data.workspace.status === "active" &&
    data.group.status === "active" &&
    expense?.status === "active" &&
    expense.created_by.id === myId;

  // Either person on a debt may record a payment against it, but not a Viewer,
  // and not once the workspace or group is archived. The server still decides.
  const payable =
    !!data &&
    data.workspace.status === "active" &&
    data.group.status === "active" &&
    data.workspace.role !== "viewer" &&
    expense?.status === "active";

  const names = new Map<string, string>();
  for (const participant of data?.participants ?? []) {
    names.set(participant.user_id, participant.display_name);
  }
  const nameOf = (userId: string, fallback?: string | null) =>
    userId === myId ? "You" : (names.get(userId) ?? fallback ?? "Former participant");

  /** Who owes whom; the amount goes beside it, so the names keep the line. */
  function debtPeople(debt: Debt): string {
    const creditor = debt.creditor_id === myId ? "you" : nameOf(debt.creditor_id);
    if (debt.debtor_id === myId) return `You owe ${creditor}`;
    return `${nameOf(debt.debtor_id)} owes ${creditor}`;
  }

  function reload() {
    query.reload();
    history.reload();
    setRefreshToken((n) => n + 1);
  }

  function startReverse() {
    setNotice(null);
    setReasonProblem(undefined);
    setStep("reason");
  }

  function cancelReverse() {
    setStep("view");
    setReason("");
    setReasonProblem(undefined);
  }

  function confirmReverse() {
    if (confirming.current || inFlight.current) return;
    const problem = reasonError(reason, REASON_MAX);
    setReasonProblem(problem);
    if (problem) {
      AccessibilityInfo.announceForAccessibility(problem);
      return;
    }
    confirming.current = true;
    const closed = () => {
      confirming.current = false;
    };
    Alert.alert(
      "Reverse this expense?",
      "Its shares and the debts it made are cancelled for everyone in the group. This can't be undone.",
      [
        { text: "Cancel", style: "cancel", onPress: closed },
        {
          text: "Reverse",
          style: "destructive",
          onPress: () => {
            closed();
            return reverse();
          },
        },
      ],
      { cancelable: true, onDismiss: closed },
    );
  }

  async function reverse() {
    if (!expense || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setNotice(null);
    try {
      const answer = await reverseExpense(workspaceId, expense, cleanMultiline(reason));
      setReversed({ expense: answer, base: data });
      setStep("view");
      setReason("");
      AccessibilityInfo.announceForAccessibility("Expense reversed");
      reload();
    } catch (error) {
      const message = messageFor(error);
      setNotice(message);
      AccessibilityInfo.announceForAccessibility(message);
      // The expense moved on, can no longer change, or is gone or out of
      // reach: show it as it is now.
      if (error instanceof ApiError && [403, 404, 409, 412].includes(error.status)) reload();
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <Screen onRefresh={reload} refreshing={query.loading && data !== undefined}>
      <Stack.Screen options={{ title: expense?.title ?? "Expense" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={reload}
      >
        {data && expense ? (
          <>
            <ExpenseHeader expense={expense} />
            <Notice message={notice} />
            <View style={styles.list}>
              <Row title="Date" detail={formatDay(expense.expense_date)} />
              <Row title="Category" detail={expense.category.name ?? "Uncategorised"} />
              <Row
                title="Added by"
                detail={nameOf(expense.created_by.id, expense.created_by.display_name)}
              />
              <Row title="For you" detail={myNetText(expense)} />
            </View>
            {expense.description ? (
              <Text style={styles.body}>{expense.description}</Text>
            ) : null}

            <Text style={styles.heading} accessibilityRole="header">
              Paid by
            </Text>
            <View style={styles.list}>
              {expense.payers.map((payer) => (
                <Row
                  key={payer.user_id}
                  title={nameOf(payer.user_id)}
                  detail={formatAmount(payer.amount, expense.amount.currency)}
                />
              ))}
            </View>

            <Text style={styles.heading} accessibilityRole="header">
              Split
            </Text>
            <Text style={styles.muted}>{SPLIT_METHOD_LABELS[expense.split_method]}</Text>
            <View style={styles.list}>
              {expense.splits.map((line) => (
                <Row
                  key={line.user_id}
                  title={nameOf(line.user_id)}
                  subtitle={splitInput(line, expense.amount.currency)}
                  detail={formatAmount(line.share, expense.amount.currency)}
                />
              ))}
            </View>

            <Attachments
              key={expense.id}
              workspaceId={workspaceId}
              target={{ kind: "expenses", id: expense.id }}
              purpose="expense_receipt"
              noun="Receipt"
              items={expense.attachments}
              nameOf={nameOf}
              canAdd={canAttachReceipt(expense, myId, data.workspace, data.group, data.participants)}
              canRemove={(item) =>
                canRemoveReceipt(item, expense, myId, data.workspace, data.group, data.participants)
              }
              onChanged={query.reload}
              start={receipt}
            />

            <Text style={styles.heading} accessibilityRole="header">
              Open debts
            </Text>
            {expense.debts.filter(isOpenDebt).length === 0 ? (
              <Text style={styles.muted}>
                {expense.status === "reversed"
                  ? "None: the expense was reversed."
                  : "None: nobody owes anything for this expense."}
              </Text>
            ) : (
              <View style={styles.list}>
                {expense.debts.filter(isOpenDebt).map((debt) => (
                  <View key={debt.id} style={styles.list}>
                    <Row
                      title={debtPeople(debt)}
                      detail={formatAmount(debt.outstanding, expense.amount.currency)}
                      accessibilityHint="Opens the debt and its history"
                      onPress={() =>
                        router.push({
                          pathname: "/workspaces/[workspaceId]/debts/[debtId]",
                          params: { workspaceId, debtId: debt.id },
                        })
                      }
                    />
                    {payable && (debt.debtor_id === myId || debt.creditor_id === myId) ? (
                      <Button
                        title="Record payment"
                        variant="secondary"
                        onPress={() =>
                          router.push({
                            pathname: "/workspaces/[workspaceId]/settle/pay/[debtId]",
                            params: { workspaceId, debtId: debt.id },
                          })
                        }
                      />
                    ) : null}
                  </View>
                ))}
              </View>
            )}

            {reversible && step === "view" ? (
              <View style={styles.danger}>
                {editable ? (
                  <Button
                    title="Edit expense"
                    variant="secondary"
                    onPress={() =>
                      router.push({
                        pathname:
                          "/workspaces/[workspaceId]/groups/[groupId]/expenses/[expenseId]/edit",
                        params: { workspaceId, groupId, expenseId: expense.id },
                      })
                    }
                  />
                ) : null}
                <Button title="Reverse expense" variant="danger" onPress={startReverse} />
              </View>
            ) : null}
            {reversible && step === "reason" ? (
              <View style={styles.danger}>
                <TextField
                  label="Why reverse it?"
                  value={reason}
                  onChangeText={(text) => {
                    setReason(text);
                    if (reasonProblem) setReasonProblem(undefined);
                  }}
                  error={reasonProblem}
                  multiline
                  // maxLength counts UTF-16 units (an emoji is two); the validator counts characters.
                  maxLength={REASON_MAX * 2}
                  editable={!busy}
                  placeholder="Everyone in the group can read this."
                />
                <Button
                  title="Continue"
                  variant="danger"
                  onPress={confirmReverse}
                  busy={busy}
                />
                <Button
                  title="Cancel"
                  variant="secondary"
                  onPress={cancelReverse}
                  disabled={busy}
                />
              </View>
            ) : null}
            {guestsOwn ? <Text style={styles.muted}>{GUESTS_CANT_CHANGE}</Text> : null}
            {!guestsOwn && !reversible && expense.status === "active" && expense.has_completed_settlements ? (
              <Text style={styles.muted}>
                {"Money has already been settled against this expense, so it can't be edited or reversed."}
              </Text>
            ) : null}

            <Text style={styles.heading} accessibilityRole="header">
              History
            </Text>
            <Loadable
              loading={history.loading}
              error={history.error}
              hasData={history.data !== undefined}
              onRetry={history.reload}
            >
              <View style={styles.list}>
                {(history.data ?? []).map((revision) => (
                  <View key={revision.revision_no} style={styles.revision}>
                    <Text style={styles.revisionTitle}>
                      {REVISION_KIND_LABELS[revision.kind] ?? "Changed"}
                    </Text>
                    <Text style={styles.muted}>
                      {`${nameOf(revision.created_by.id, revision.created_by.display_name)} · ${formatMoment(revision.created_at)}`}
                    </Text>
                    {revision.reason ? (
                      <Text style={styles.body}>{revision.reason}</Text>
                    ) : null}
                  </View>
                ))}
              </View>
            </Loadable>

            <ExpenseComments
              workspaceId={workspaceId}
              expense={expense}
              workspace={data.workspace}
              group={data.group}
              participants={data.participants}
              myId={myId}
              refreshToken={refreshToken}
            />
          </>
        ) : null}
      </Loadable>
    </Screen>
  );
}

function ExpenseHeader({ expense }: { expense: Expense }) {
  const styles = useStyles();
  return (
    <View style={styles.header}>
      <Text style={styles.title}>{expense.title}</Text>
      <Text style={styles.amount}>
        {formatAmount(expense.amount.amount, expense.amount.currency)}
      </Text>
      {expense.status === "reversed" ? (
        <Text style={styles.reversed}>Reversed: no longer counts towards balances</Text>
      ) : (
        <Text style={styles.muted}>Active</Text>
      )}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  header: { gap: space.xs },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  amount: { fontSize: 20, fontWeight: "600", color: colors.text },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  muted: { fontSize: 15, color: colors.muted },
  body: { fontSize: 15, color: colors.text },
  reversed: { fontSize: 14, color: colors.danger },
  list: { gap: space.xs },
  danger: { marginTop: space.lg, gap: space.xs },
  revision: {
    gap: 2,
    paddingVertical: 12,
    paddingHorizontal: space.md,
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  revisionTitle: { fontSize: 16, fontWeight: "600", color: colors.text },
}));
