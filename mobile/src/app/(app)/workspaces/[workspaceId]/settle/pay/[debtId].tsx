import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { getDebt } from "../../../../../../api/debts";
import { AbortedError, ApiError, messageFor, SignedOutError } from "../../../../../../api/errors";
import { getGroup } from "../../../../../../api/groups";
import { listAccountsOf, revealAccountOf } from "../../../../../../api/paymentAccounts";
import {
  canAttachProof,
  METHOD_LABELS,
  METHODS,
  NOTE_MAX,
  recordSettlement,
  type Settlement,
  type SettlementMethod,
} from "../../../../../../api/settlements";
import { getGroupWorkspace } from "../../../../../../api/sharedGroups";
import { useSession } from "../../../../../../auth/useSession";
import { formatMinor } from "../../../../../../data/expenseForm";
import { newIdempotencyKey } from "../../../../../../data/idempotency";
import { formatAmount } from "../../../../../../data/money";
import {
  checkPayment,
  GROUP_ARCHIVED_PAYMENTS,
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
import { RevealNumber } from "../../../../../../ui/RevealNumber";
import { ProviderLogo } from "../../../../../../ui/ProviderLogo";
import { Fact } from "../../../../../../ui/Row";
import { Screen } from "../../../../../../ui/Screen";
import { TextField } from "../../../../../../ui/TextField";
import { makeStyles, space } from "../../../../../../ui/theme";

const METHOD_OPTIONS = METHODS.map((value) => ({ value, label: METHOD_LABELS[value] }));

/** Refusals after which the debt is read again, since it has changed or gone. */
const RELOAD_ON = new Set([
  "debt_not_found",
  "debt_not_open",
  "settlement_exceeds_outstanding",
  "forbidden",
]);

/** The key was already used for a payment with other details: one was saved. */
const ALREADY_SAVED =
  "A payment from this screen was already saved. Check Settle up before recording another.";

/**
 * The key of a payment sent without a definite answer (a lost reply, a
 * timeout, a server error), by debt, for as long as the app runs. Leaving and
 * opening the screen again then tries with the same key, so a payment saved
 * behind a lost reply is never recorded twice. A key is dropped once a request
 * with it is answered: saved, or refused with a 4xx.
 */
const unansweredKeys = new Map<string, string>();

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
  const styles = useStyles();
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
        getGroupWorkspace(workspaceId, signal),
        getDebt(workspaceId, debtId, signal),
      ]);
      // The group says whether it's archived. A group that can't be read is
      // left to the server, which refuses a payment there anyway.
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

  // The form starts once the debt has loaded and keeps what was typed when it loads again.
  const [edited, setEdited] = useState<PaymentForm | null>(null);
  const [attempted, setAttempted] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [done, setDone] = useState<Settlement | null>(null);
  // Set when this screen must not send again: why, in words for the person.
  const [stopped, setStopped] = useState<string | null>(null);
  const inFlight = useRef(false);
  // One key for every try on this screen, edits included, until one is saved.
  // A reply lost to a timeout may hide a saved payment: the same key then
  // replays it (same details) or is refused as reused (other details), so a
  // second payment is never recorded. A refused request stores nothing, so
  // the same key can carry corrected details.
  const key = useRef<string | null>(null);

  const debt = data?.debt;
  const currency = debt?.outstanding.currency ?? "";
  const payable = debt ? payableUnits(debt) : null;
  const blocked =
    stopped ?? (data ? whyCantPay(data.workspace, data.debt, myId, payable, data.group) : null);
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
    key.current ??= unansweredKeys.get(debtId) ?? newIdempotencyKey();
    unansweredKeys.set(debtId, key.current);
    inFlight.current = true;
    setSaving(true);
    try {
      const recorded = await recordSettlement(workspaceId, checked.body, key.current);
      unansweredKeys.delete(debtId);
      key.current = null;
      setDone(recorded);
      announce(resultText(recorded));
    } catch (error) {
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        unansweredKeys.delete(debtId);
      }
      const code = error instanceof ApiError ? error.code : null;
      if (code === "idempotency_key_reused" || code === "group_archived") {
        // The key stays: no new key may send this again from here.
        const message = code === "group_archived" ? GROUP_ARCHIVED_PAYMENTS : ALREADY_SAVED;
        setStopped(message);
        announce(message);
        query.reload();
        return;
      }
      const message = messageFor(error);
      setNotice(message);
      announce(message);
      if (code !== null && RELOAD_ON.has(code)) query.reload();
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  function finish() {
    if (router.canGoBack()) router.back();
    else router.replace({ pathname: "/workspaces/[workspaceId]/settle", params: { workspaceId } });
  }

  /** Replaces this screen, so going back never lands on the form again. */
  function addProof() {
    if (!done) return;
    router.replace({
      pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
      params: { workspaceId, settlementId: done.id },
    });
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
            {data &&
            canAttachProof({ ...done, attachments: [] }, myId, data.workspace, data.group) ? (
              <Button title="Add proof" variant="secondary" onPress={addProof} />
            ) : null}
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
              <Fact
                label="Still owed"
                value={formatAmount(debt.outstanding.amount, currency)}
              />
              {partlyPending && payable !== null ? (
                <Fact
                  label="Left to pay"
                  note="After payments waiting to be confirmed"
                  value={formatAmount(formatMinor(payable, currency), currency)}
                />
              ) : null}
            </View>
            {iOwe && other ? (
              <PayeeAccounts workspaceId={workspaceId} userId={other.id} name={otherName} />
            ) : null}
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

/**
 * Where to send the money: the payee's active accounts, masked, each with a
 * reveal and copy. The API shows them only to someone who owes that person
 * (or has a payment to them waiting), and audits each reveal.
 */
function PayeeAccounts({
  workspaceId,
  userId,
  name,
}: {
  workspaceId: string;
  userId: string;
  name: string;
}) {
  const styles = useStyles();
  const load = useCallback(
    (signal: AbortSignal) => listAccountsOf(workspaceId, userId, signal),
    [workspaceId, userId],
  );
  const query = useQuery(load);
  const accounts = query.data;
  return (
    <View style={styles.list}>
      <Text style={styles.subtitle}>Where to pay {name}</Text>
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={accounts !== undefined}
        onRetry={query.reload}
      >
        {accounts && accounts.length === 0 ? (
          <Text style={styles.muted}>{`${name} hasn't added a payment account yet.`}</Text>
        ) : null}
        {accounts?.map((account) => {
          const label = `${account.provider.name} ${account.masked_number}`;
          return (
            <View key={account.id} style={styles.account}>
              <View style={styles.payee}>
                <ProviderLogo provider={account.provider} />
                <View style={styles.names}>
                  <Text style={styles.body}>{account.account_title}</Text>
                  <Text style={styles.muted}>
                    {account.is_default ? `${label} · Default` : label}
                  </Text>
                </View>
              </View>
              <RevealNumber
                label={label}
                reveal={() => revealAccountOf(workspaceId, userId, account.id)}
              />
            </View>
          );
        })}
      </Loadable>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  form: { gap: space.md },
  subtitle: { fontSize: 17, fontWeight: "600", color: colors.text },
  account: {
    gap: space.xs,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  payee: { flexDirection: "row", alignItems: "center", gap: 12 },
  names: { flex: 1 },
  header: { gap: space.xs },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  body: { fontSize: 16, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  error: { fontSize: 13, color: colors.danger },
  list: { gap: space.xs },
}));
