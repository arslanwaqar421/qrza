import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, StyleSheet, Text, View } from "react-native";

import { getDebt } from "../../../../../../api/debts";
import { ApiError, messageFor } from "../../../../../../api/errors";
import {
  METHOD_LABELS,
  METHODS,
  NOTE_MAX,
  recordSettlement,
  type Settlement,
  type SettlementMethod,
} from "../../../../../../api/settlements";
import { getWorkspace } from "../../../../../../api/workspaces";
import { useSession } from "../../../../../../auth/useSession";
import { formatMinor } from "../../../../../../data/expenseForm";
import { newIdempotencyKey } from "../../../../../../data/idempotency";
import { formatAmount } from "../../../../../../data/money";
import {
  checkPayment,
  minorUnits,
  newPaymentForm,
  type PaymentForm,
  payableUnits,
  whyCantPay,
} from "../../../../../../data/settleUp";
import { useQuery } from "../../../../../../data/useQuery";
import { Button } from "../../../../../../ui/Button";
import { Choice } from "../../../../../../ui/Choice";
import { Loadable } from "../../../../../../ui/Loadable";
import { Notice } from "../../../../../../ui/Notice";
import { Row } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";
import { TextField } from "../../../../../../ui/TextField";
import { colors, space } from "../../../../../../ui/theme";

const METHOD_OPTIONS = METHODS.map((value) => ({ value, label: METHOD_LABELS[value] }));

/** Refusals after which the debt is read again, since it has changed or gone. */
const RELOAD_ON = new Set([
  "debt_not_found",
  "debt_not_open",
  "settlement_exceeds_outstanding",
  "group_archived",
  "forbidden",
]);

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

function resultText(settlement: Settlement): string {
  if (settlement.status === "completed") return "Payment recorded. The debt has gone down.";
  if (settlement.status === "pending") {
    const name = settlement.recipient.display_name ?? "The other person";
    return `Payment recorded. It's waiting for ${name} to confirm it.`;
  }
  return "Payment recorded.";
}

export default function RecordPayment() {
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
      return { workspace, debt };
    },
    [workspaceId, debtId],
  );
  const query = useQuery(load);
  const data = query.data;

  // The form starts once the debt has loaded and keeps what was typed when it loads again.
  const [edited, setEdited] = useState<PaymentForm | null>(null);
  const [attempted, setAttempted] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [done, setDone] = useState<Settlement | null>(null);
  const inFlight = useRef(false);
  // The key of this payment attempt and the body it was sent with: a retry of
  // the same body reuses it, so the payment is recorded once; any change to
  // the form makes a new one.
  const attempt = useRef<{ key: string; body: string } | null>(null);

  const debt = data?.debt;
  const currency = debt?.outstanding.currency ?? "";
  const payable = debt ? payableUnits(debt) : null;
  const blocked = data ? whyCantPay(data.workspace, data.debt, myId, payable) : null;
  const form = edited ?? (debt && payable !== null ? newPaymentForm(payable, currency) : null);
  const checked =
    form && debt && payable !== null ? checkPayment(form, debt.id, currency, payable) : null;
  const errors = attempted && checked && !checked.ok ? checked.errors : undefined;

  function update(patch: Partial<PaymentForm>) {
    if (!form) return;
    setEdited({ ...form, ...patch });
  }

  async function save() {
    if (inFlight.current || !checked) return;
    setAttempted(true);
    setNotice(null);
    if (!checked.ok) {
      announce(checked.first);
      return;
    }
    const body = JSON.stringify(checked.body);
    if (attempt.current?.body !== body) attempt.current = { key: newIdempotencyKey(), body };
    const key = attempt.current.key;
    inFlight.current = true;
    setSaving(true);
    try {
      const recorded = await recordSettlement(workspaceId, checked.body, key);
      attempt.current = null;
      setDone(recorded);
      announce(resultText(recorded));
    } catch (error) {
      // That key went with other details: the next try gets a new one.
      if (error instanceof ApiError && error.code === "idempotency_key_reused") {
        attempt.current = null;
      }
      const message = messageFor(error);
      setNotice(message);
      announce(message);
      if (error instanceof ApiError && RELOAD_ON.has(error.code)) query.reload();
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  function finish() {
    if (router.canGoBack()) router.back();
    else router.replace({ pathname: "/workspaces/[workspaceId]/settle", params: { workspaceId } });
  }

  const iOwe = !!debt && debt.debtor.id === myId;
  const other = debt ? (iOwe ? debt.creditor : debt.debtor) : null;
  const otherName = other?.display_name ?? "Former member";
  const outstanding = debt ? minorUnits(debt.outstanding.amount, currency) : null;
  // Payments waiting for an answer already count against the debt.
  const partlyPending = payable !== null && outstanding !== null && payable < outstanding;
  const confirms = data?.workspace.settlement_policy === "recipient_confirmation";

  return (
    <Screen>
      <Stack.Screen options={{ title: "Record payment" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={query.reload}
      >
        {done ? (
          <View style={styles.form}>
            <Text style={styles.title}>
              {formatAmount(done.amount.amount, done.amount.currency)}
            </Text>
            <Text style={styles.body} accessibilityRole="alert">
              {resultText(done)}
            </Text>
            <Button title="Done" onPress={finish} />
          </View>
        ) : null}
        {!done && data && debt ? (
          <View style={styles.form}>
            <View style={styles.header}>
              <Text style={styles.title}>
                {iOwe ? `You pay ${otherName}` : `${otherName} pays you`}
              </Text>
              <Text style={styles.muted}>{debt.expense_title ?? "Expense"}</Text>
            </View>
            <View style={styles.list}>
              <Row
                title="Still owed"
                detail={formatAmount(debt.outstanding.amount, currency)}
              />
              {partlyPending && payable !== null ? (
                <Row
                  title="Left to pay"
                  subtitle="After payments waiting to be confirmed"
                  detail={formatAmount(formatMinor(payable, currency), currency)}
                />
              ) : null}
            </View>
            {blocked ? <Text style={styles.muted}>{blocked}</Text> : null}
            {!blocked && form ? (
              <>
                <Notice message={notice} />
                <TextField
                  label={`Amount (${currency})`}
                  value={form.amount}
                  onChangeText={(amount) => update({ amount })}
                  error={errors?.amount}
                  keyboardType={currency === "JPY" ? "number-pad" : "decimal-pad"}
                  maxLength={40}
                  editable={!saving}
                />
                <Choice<SettlementMethod | "">
                  label="How was it paid?"
                  options={METHOD_OPTIONS}
                  value={form.method}
                  onChange={(method) => update({ method })}
                  disabled={saving}
                />
                {errors?.method ? (
                  <Text style={styles.error} accessibilityLiveRegion="polite">
                    {errors.method}
                  </Text>
                ) : null}
                <TextField
                  label="Note (optional)"
                  value={form.note}
                  onChangeText={(note) => update({ note })}
                  error={errors?.note}
                  multiline
                  // maxLength counts UTF-16 units (an emoji is two); the check counts characters.
                  maxLength={NOTE_MAX * 2}
                  editable={!saving}
                  placeholder="People in the group can read this."
                />
                <Text style={styles.muted}>
                  {iOwe
                    ? confirms
                      ? `${otherName} will be asked to confirm it before the debt goes down.`
                      : "The debt goes down as soon as it's recorded."
                    : "Recording money you received lowers the debt at once."}
                </Text>
                <Button title="Record payment" onPress={save} busy={saving} />
              </>
            ) : null}
          </View>
        ) : null}
      </Loadable>
    </Screen>
  );
}

const styles = StyleSheet.create({
  form: { gap: space.md },
  header: { gap: space.xs },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  body: { fontSize: 16, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  error: { fontSize: 13, color: colors.danger },
  list: { gap: space.xs },
});
