import { useRouter } from "expo-router";
import { type ReactNode, useRef, useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { ApiError, messageFor } from "../api/errors";
import type { PersonRef } from "../api/expenses";
import type { Group } from "../api/groups";
import {
  canAttachProof,
  METHOD_LABELS,
  METHODS,
  NOTE_MAX,
  type Settlement,
  type SettlementMethod,
} from "../api/settlements";
import type { GroupWorkspace } from "../api/workspaces";
import { formatMinor } from "../data/expenseForm";
import { newIdempotencyKey } from "../data/idempotency";
import { formatAmount } from "../data/money";
import {
  checkPayment,
  GROUP_ARCHIVED_PAYMENTS,
  newPaymentForm,
  type PaymentForm,
  type PaymentValues,
} from "../data/settleUp";
import { Button } from "./Button";
import { Choice } from "./Choice";
import { Notice } from "./Notice";
import { PayeeAccounts } from "./PayeeAccounts";
import { TextField } from "./TextField";
import { makeStyles, space } from "./theme";

const METHOD_OPTIONS = METHODS.map((value) => ({ value, label: METHOD_LABELS[value] }));

/** Refusals after which what is owed is read again, since it has changed or gone. */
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
 * timeout, a server error), by what it pays, for as long as the app runs. Leaving
 * and opening the screen again then tries with the same key, so a payment saved
 * behind a lost reply is never recorded twice. A key is dropped once a request
 * with it is answered: saved, or refused with a 4xx.
 */
const unansweredKeys = new Map<string, string>();

function announce(message: string) {
  AccessibilityInfo.announceForAccessibility(message);
}

function resultText({ status, recipient }: Settlement, several: boolean): string {
  if (status === "completed") {
    return several
      ? "Payment recorded. The debts have gone down."
      : "Payment recorded. The debt has gone down.";
  }
  if (status === "pending") {
    const name = recipient.display_name ?? "The other person";
    return `Payment recorded. It's waiting for ${name} to confirm it.`;
  }
  return "Payment recorded.";
}

type Props = {
  workspace: GroupWorkspace;
  /** The group of the debt, when there is one group and it could be read. */
  group: Group | null;
  myId: string | null;
  other: PersonRef | null;
  /** The signed-in person pays; otherwise they record money they received. */
  iOwe: boolean;
  currency: string;
  /** What can be paid at most, in minor units; null when it can't be read. */
  payable: bigint | null;
  /** Why nothing can be recorded here, or null. */
  blocked: string | null;
  /** What this payment is for: one key for every try at it (see unansweredKeys). */
  subject: string;
  /** Under the title: which bill or bills. */
  about: string;
  /** What is owed, above the form. */
  children?: ReactNode;
  /** Under the amount, from the amount typed when it is a right one. */
  below?: (units: bigint) => ReactNode;
  send: (values: PaymentValues, key: string) => Promise<Settlement[]>;
  reload: () => void;
};

/** Record a payment, over one debt or several: the form, sending it once, and the result. */
export function RecordPaymentForm(props: Props) {
  const { workspace, group, myId, other, iOwe, currency, payable, subject, send, reload } = props;
  const styles = useStyles();
  const router = useRouter();
  // The form starts with what is owed and keeps what was typed when that loads again.
  const [edited, setEdited] = useState<PaymentForm | null>(null);
  const [attempted, setAttempted] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [done, setDone] = useState<{ settlements: Settlement[]; units: bigint } | null>(null);
  // Set when this screen must not send again: why, in words for the person.
  const [stopped, setStopped] = useState<string | null>(null);
  const inFlight = useRef(false);
  // One key for every try on this screen, edits included, until one is saved.
  // A reply lost to a timeout may hide a saved payment: the same key then
  // replays it (same details) or is refused as reused (other details), so a
  // second payment is never recorded. A refused request stores nothing, so
  // the same key can carry corrected details.
  const key = useRef<string | null>(null);

  const otherName = other?.display_name ?? "Former member";
  const blocked = stopped ?? props.blocked;
  const form = edited ?? (payable !== null ? newPaymentForm(payable, currency) : null);
  const checked = form && payable !== null ? checkPayment(form, currency, payable) : null;
  const errors = attempted && checked && !checked.ok ? checked.errors : undefined;
  const typed =
    form && payable !== null ? checkPayment({ ...form, method: "other", note: "" }, currency, payable) : null;
  const confirms = workspace.settlement_policy === "recipient_confirmation";

  function update(patch: Partial<PaymentForm>) {
    if (form) setEdited({ ...form, ...patch });
  }

  async function save() {
    if (inFlight.current || !checked) return;
    setAttempted(true);
    setNotice(null);
    if (!checked.ok) {
      announce(checked.first);
      return;
    }
    key.current ??= unansweredKeys.get(subject) ?? newIdempotencyKey();
    unansweredKeys.set(subject, key.current);
    inFlight.current = true;
    setSaving(true);
    try {
      const settlements = await send(checked.values, key.current);
      unansweredKeys.delete(subject);
      key.current = null;
      setDone({ settlements, units: checked.values.units });
      announce(resultText(settlements[0], settlements.length > 1));
    } catch (error) {
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        unansweredKeys.delete(subject);
      }
      const code = error instanceof ApiError ? error.code : null;
      if (code === "idempotency_key_reused" || code === "group_archived") {
        // The key stays: no new key may send this again from here.
        const message = code === "group_archived" ? GROUP_ARCHIVED_PAYMENTS : ALREADY_SAVED;
        setStopped(message);
        announce(message);
        reload();
        return;
      }
      const message = messageFor(error);
      setNotice(message);
      announce(message);
      if (code !== null && RELOAD_ON.has(code)) reload();
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  function finish() {
    if (router.canGoBack()) router.back();
    else {
      router.replace({
        pathname: "/workspaces/[workspaceId]/settle",
        params: { workspaceId: workspace.id },
      });
    }
  }

  if (done) {
    const [first] = done.settlements;
    /** Replaces this screen, so going back never lands on the form again. */
    const addProof = () =>
      router.replace({
        pathname: "/workspaces/[workspaceId]/payments/[settlementId]",
        params: { workspaceId: workspace.id, settlementId: first.id },
      });
    return (
      <View style={styles.form}>
        <Text style={styles.title}>{formatAmount(formatMinor(done.units, currency), currency)}</Text>
        <Text style={styles.body} accessibilityRole="alert">
          {resultText(first, done.settlements.length > 1)}
        </Text>
        {canAttachProof({ ...first, attachments: [] }, myId, workspace, group) ? (
          <Button title="Add proof" variant="secondary" onPress={addProof} />
        ) : null}
        <Button title="Done" onPress={finish} />
      </View>
    );
  }
  return (
    <View style={styles.form}>
      <View style={styles.header}>
        <Text style={styles.title}>
          {iOwe ? `You pay ${otherName}` : `${otherName} pays you`}
        </Text>
        <Text style={styles.muted}>{props.about}</Text>
      </View>
      {props.children}
      {iOwe && other ? (
        <PayeeAccounts workspace={workspace} userId={other.id} name={otherName} />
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
          {typed?.ok ? props.below?.(typed.values.units) : null}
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
  );
}

const useStyles = makeStyles((colors) => ({
  form: { gap: space.md },
  header: { gap: space.xs },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  body: { fontSize: 16, color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  error: { fontSize: 13, color: colors.danger },
}));
