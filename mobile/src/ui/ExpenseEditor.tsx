import { useEffect, useRef, useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import type { Category } from "../api/categories";
import { AbortedError, messageFor } from "../api/errors";
import {
  DESCRIPTION_MAX,
  type ExpenseInput,
  previewSplit,
  REASON_MAX,
  type SplitMethod,
  type SplitPreview,
  TITLE_MAX,
} from "../api/expenses";
import { type RecurringInput, REPEAT_UNITS } from "../api/recurring";
import {
  checkExpenseForm,
  type DateChoice,
  type ExpenseForm,
  type FormContext,
  type InputMethod,
  ledgerOf,
  own,
  type PayerMode,
  recurringInputOf,
} from "../data/expenseForm";
import { formatAmount } from "../data/money";
import { Button } from "./Button";
import { Check } from "./Check";
import { Choice } from "./Choice";
import { Notice } from "./Notice";
import { Row } from "./Row";
import { TextField } from "./TextField";
import { makeStyles, space } from "./theme";

const PAYER_MODES = [
  { value: "me", label: "I paid" },
  { value: "other", label: "Someone else paid" },
  { value: "several", label: "Several people" },
] as const satisfies readonly { value: PayerMode; label: string }[];

const SPLIT_METHODS = [
  { value: "equal", label: "Equally" },
  { value: "exact", label: "Exact amounts" },
  { value: "percentage", label: "Percentages" },
  { value: "shares", label: "Shares" },
] as const satisfies readonly { value: SplitMethod; label: string }[];

const DATE_CHOICES = [
  { value: "today", label: "Today" },
  { value: "yesterday", label: "Yesterday" },
  { value: "other", label: "Another day" },
] as const satisfies readonly { value: DateChoice; label: string }[];

const REPEAT_CHOICES = [
  { value: "none", label: "Doesn't repeat" },
  { value: "once", label: "Once on a later date" },
  { value: "daily", label: "Daily" },
  { value: "weekly", label: "Weekly" },
  { value: "monthly", label: "Monthly" },
  { value: "yearly", label: "Yearly" },
] as const satisfies readonly { value: ExpenseForm["repeat"]; label: string }[];

const INPUT_LABELS: Record<InputMethod, string> = {
  exact: "Amount for",
  percentage: "Percent for",
  shares: "Shares for",
};

type Props = {
  form: ExpenseForm;
  setForm: (update: (form: ExpenseForm) => ExpenseForm) => void;
  context: FormContext;
  /** A person's name to show; "You" for the signed-in person. */
  nameOf: (userId: string) => string;
  categories: Category[];
  workspaceId: string;
  groupId: string;
  /** An edit: it takes an optional reason and keeps the saved split's order. */
  editing?: boolean;
  saveLabel: string;
  notice: string | null;
  setNotice: (message: string | null) => void;
  /** Saves the checked expense; a rejection is shown as a notice. */
  onSave: (body: ExpenseInput, reason: string | null) => Promise<void>;
  /** Saves it as a scheduled or recurring expense; the repeat options show only when given. */
  onSchedule?: (input: RecurringInput) => Promise<void>;
  /** Called with a save's error after it is shown, e.g. to reload. */
  onSaveError?: (error: unknown) => void;
};

/**
 * The expense form: what it was, who paid and how it's shared. "Check split"
 * asks the API for each person's share; Save appears once the shares shown
 * match the form, and stays until the money part of the form changes.
 */
export function ExpenseEditor({
  form,
  setForm,
  context,
  nameOf,
  categories,
  workspaceId,
  groupId,
  editing = false,
  saveLabel,
  notice,
  setNotice,
  onSave,
  onSchedule,
  onSaveError,
}: Props) {
  const styles = useStyles();
  const [attempted, setAttempted] = useState(false);
  const [checking, setChecking] = useState(false);
  const [saving, setSaving] = useState(false);
  const [preview, setPreview] = useState<{ key: string; result: SplitPreview } | null>(null);
  const inFlight = useRef(false);
  const previewRequest = useRef<AbortController | null>(null);

  // A preview still running when the screen goes away is cancelled.
  useEffect(() => () => previewRequest.current?.abort(), []);

  const checked = checkExpenseForm(form, context, { withReason: editing, keepOrder: editing });
  // The shares don't depend on when it's added, so a date still being typed for
  // a schedule doesn't hide a split already checked.
  const shares =
    form.repeat === "none"
      ? checked
      : checkExpenseForm({ ...form, repeat: "none", dateChoice: "today" }, context);
  const ledgerKey = shares.ok ? JSON.stringify(ledgerOf(shares.body)) : null;
  const current = preview !== null && preview.key === ledgerKey ? preview.result : null;
  const errors = attempted && !checked.ok ? checked.errors : undefined;
  const busy = checking || saving;
  const { currency, me, active } = context;

  function update(patch: Partial<ExpenseForm>) {
    setForm((previous) => ({ ...previous, ...patch }));
  }

  function failed(message: string) {
    setNotice(message);
    AccessibilityInfo.announceForAccessibility(message);
  }

  async function checkSplit() {
    if (inFlight.current) return;
    setAttempted(true);
    setNotice(null);
    if (!checked.ok) {
      AccessibilityInfo.announceForAccessibility(checked.first);
      return;
    }
    const key = JSON.stringify(ledgerOf(checked.body));
    const controller = new AbortController();
    previewRequest.current = controller;
    inFlight.current = true;
    setChecking(true);
    try {
      const result = await previewSplit(
        workspaceId,
        groupId,
        ledgerOf(checked.body),
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setPreview({ key, result });
      AccessibilityInfo.announceForAccessibility("Split checked. Review the shares, then save.");
    } catch (error) {
      if (controller.signal.aborted || error instanceof AbortedError) return;
      setPreview(null);
      failed(messageFor(error));
    } finally {
      if (previewRequest.current === controller) previewRequest.current = null;
      inFlight.current = false;
      setChecking(false);
    }
  }

  async function save() {
    if (inFlight.current) return;
    setAttempted(true);
    setNotice(null);
    if (!checked.ok) {
      AccessibilityInfo.announceForAccessibility(checked.first);
      return;
    }
    inFlight.current = true;
    setSaving(true);
    try {
      if (!checked.schedule) await onSave(checked.body, checked.reason);
      else if (onSchedule) await onSchedule(recurringInputOf(checked.body, checked.schedule));
      // Saved: the screen moves on, so the form stays locked.
    } catch (error) {
      failed(messageFor(error));
      inFlight.current = false;
      setSaving(false);
      onSaveError?.(error);
    }
  }

  const others = context.people.filter((id) => id !== me && active.has(id));
  const method = form.splitMethod;

  return (
    <View style={styles.form}>
      <Notice message={notice} />
      <TextField
        label="Title"
        value={form.title}
        onChangeText={(title) => update({ title })}
        error={errors?.title}
        // maxLength counts UTF-16 units (an emoji is two); the validators count characters.
        maxLength={TITLE_MAX * 2}
        editable={!busy}
        placeholder="Dinner, fuel, rent…"
      />
      <TextField
        label={`Amount (${currency})`}
        value={form.amount}
        onChangeText={(amount) => update({ amount })}
        error={errors?.amount}
        keyboardType={currency === "JPY" ? "number-pad" : "decimal-pad"}
        maxLength={40}
        editable={!busy}
        placeholder={currency === "JPY" ? "1500" : "1500.00"}
      />
      {categories.length > 0 ? (
        <Choice
          label="Category"
          options={categories.map((category) => ({ value: category.id, label: category.name }))}
          value={form.categoryId}
          onChange={(categoryId) => update({ categoryId })}
          disabled={busy}
        />
      ) : (
        <Text style={styles.muted}>No categories to pick from yet.</Text>
      )}
      <FieldError message={errors?.category} />
      {onSchedule ? (
        <Choice
          label="Repeat"
          options={REPEAT_CHOICES}
          value={form.repeat}
          onChange={(repeat) => update({ repeat })}
          disabled={busy}
        />
      ) : null}
      {form.repeat === "none" ? (
        <>
          <Choice
            label="Date"
            options={DATE_CHOICES}
            value={form.dateChoice}
            onChange={(dateChoice) => update({ dateChoice })}
            disabled={busy}
          />
          {form.dateChoice === "other" ? (
            <TextField
              label="Date (YYYY-MM-DD)"
              value={form.dateText}
              onChangeText={(dateText) => update({ dateText })}
              error={errors?.date}
              maxLength={10}
              editable={!busy}
              placeholder={context.today}
              keyboardType="numbers-and-punctuation"
            />
          ) : (
            <FieldError message={errors?.date} />
          )}
        </>
      ) : (
        <TextField
          label={form.repeat === "once" ? "Date to add it" : "First date"}
          value={form.startText}
          onChangeText={(startText) => update({ startText })}
          error={errors?.date}
          maxLength={10}
          editable={!busy}
          placeholder={context.today}
          keyboardType="numbers-and-punctuation"
        />
      )}
      {form.repeat !== "none" && form.repeat !== "once" ? (
        <>
          <TextField
            label={`Every (${REPEAT_UNITS[form.repeat]}s)`}
            value={form.intervalText}
            onChangeText={(intervalText) => update({ intervalText })}
            error={errors?.interval}
            keyboardType="number-pad"
            maxLength={2}
            editable={!busy}
          />
          <TextField
            label="Ends on (optional)"
            value={form.endText}
            onChangeText={(endText) => update({ endText })}
            error={errors?.end}
            maxLength={10}
            editable={!busy}
            placeholder="YYYY-MM-DD"
            keyboardType="numbers-and-punctuation"
          />
        </>
      ) : null}
      <TextField
        label="Notes (optional)"
        value={form.description}
        onChangeText={(description) => update({ description })}
        error={errors?.description}
        multiline
        maxLength={DESCRIPTION_MAX * 2}
        editable={!busy}
      />

      <Text style={styles.heading} accessibilityRole="header">
        Paid by
      </Text>
      <Choice
        label="Who paid?"
        options={PAYER_MODES}
        value={form.payerMode}
        onChange={(payerMode) => update({ payerMode })}
        disabled={busy}
      />
      {form.payerMode === "other" ? (
        others.length > 0 ? (
          <Choice
            label="Paid by"
            options={others.map((id) => ({ value: id, label: nameOf(id) }))}
            value={form.otherPayer}
            onChange={(otherPayer) => update({ otherPayer })}
            disabled={busy}
          />
        ) : (
          <Text style={styles.muted}>Nobody else is in this group yet.</Text>
        )
      ) : null}
      {form.payerMode === "several"
        ? context.people.map((id) => (
            <TextField
              key={id}
              label={`${nameOf(id)} paid`}
              value={own(form.payerAmounts, id)}
              onChangeText={(text) =>
                setForm((previous) => ({
                  ...previous,
                  payerAmounts: { ...previous.payerAmounts, [id]: text },
                }))
              }
              error={errors?.payerAmounts[id]}
              keyboardType={currency === "JPY" ? "number-pad" : "decimal-pad"}
              maxLength={40}
              editable={!busy}
              placeholder="Leave empty if they paid nothing"
            />
          ))
        : null}
      <FieldError message={errors?.payer} />

      <Text style={styles.heading} accessibilityRole="header">
        Split
      </Text>
      <Choice
        label="How to split it"
        options={SPLIT_METHODS}
        value={method}
        onChange={(splitMethod) => update({ splitMethod })}
        disabled={busy}
      />
      {context.people.map((id) => {
        const included = form.included.includes(id);
        const problem = errors?.splitPeople[id];
        const withInput = method !== "equal" && included && active.has(id);
        return (
          <View key={id} style={styles.person}>
            <Check
              label={nameOf(id)}
              checked={included}
              onChange={(tick) =>
                setForm((previous) => ({
                  ...previous,
                  included: tick
                    ? [...previous.included.filter((other) => other !== id), id]
                    : previous.included.filter((other) => other !== id),
                }))
              }
              disabled={busy}
              error={withInput ? undefined : problem}
            />
            {withInput ? (
              <TextField
                label={`${INPUT_LABELS[method]} ${nameOf(id)}`}
                value={own(form.inputs[method], id)}
                onChangeText={(text) =>
                  setForm((previous) => ({
                    ...previous,
                    inputs: {
                      ...previous.inputs,
                      [method]: { ...previous.inputs[method], [id]: text },
                    },
                  }))
                }
                error={problem}
                keyboardType={
                  method === "exact" && currency === "JPY" ? "number-pad" : "decimal-pad"
                }
                maxLength={40}
                editable={!busy}
              />
            ) : null}
          </View>
        );
      })}
      <FieldError message={errors?.split} />

      {editing ? (
        <TextField
          label="Why change it? (optional)"
          value={form.reason}
          onChangeText={(reason) => update({ reason })}
          error={errors?.reason}
          multiline
          maxLength={REASON_MAX * 2}
          editable={!busy}
          placeholder="Everyone in the group can read this."
        />
      ) : null}

      <Button
        title="Check split"
        variant={current ? "secondary" : "primary"}
        onPress={checkSplit}
        busy={checking}
        disabled={busy}
      />
      {current ? (
        <>
          <Text style={styles.heading} accessibilityRole="header">
            {"Each person's share"}
          </Text>
          <View style={styles.list}>
            {current.shares.map((share) => (
              <Row
                key={share.user_id}
                title={nameOf(share.user_id)}
                detail={formatAmount(share.share, current.currency)}
              />
            ))}
          </View>
          <Button title={saveLabel} onPress={save} busy={saving} disabled={busy} />
        </>
      ) : (
        <Text style={styles.muted}>
          {"Check the split to see each person's share before saving."}
        </Text>
      )}
    </View>
  );
}

function FieldError({ message }: { message?: string }) {
  const styles = useStyles();
  if (!message) return null;
  return (
    <Text style={styles.error} accessibilityLiveRegion="polite">
      {message}
    </Text>
  );
}

const useStyles = makeStyles((colors) => ({
  form: { gap: space.md },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text, marginTop: space.md },
  muted: { fontSize: 15, color: colors.muted },
  error: { fontSize: 13, color: colors.danger },
  person: { gap: space.xs },
  list: { gap: space.xs },
}));
