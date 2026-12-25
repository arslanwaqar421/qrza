import { useEffect, useRef, useState } from "react";
import {
  AccessibilityInfo,
  Keyboard,
  Pressable,
  type ScrollViewInstance,
  Text,
  TextInput,
  View,
} from "react-native";

import type { Category } from "../api/categories";
import { AbortedError, messageFor } from "../api/errors";
import {
  DESCRIPTION_MAX,
  type ExpenseInput,
  REASON_MAX,
  type SplitMethod,
  TITLE_MAX,
} from "../api/expenses";
import type { LocalImage } from "../api/files";
import {
  INTERVAL_MAX,
  LATEST_END,
  type RecurringInput,
  scheduleText,
  START_AHEAD_DAYS,
} from "../api/recurring";
import { formatDay, shiftDay } from "../data/dates";
import {
  checkExpenseForm,
  dayOf,
  EARLIEST_DAY,
  type ExpenseForm,
  type FormContext,
  type FormErrors,
  type InputMethod,
  ledgerOf,
  own,
  recurringInputOf,
} from "../data/expenseForm";
import { pressKey } from "../data/keypad";
import { shortNames } from "../data/names";
import { pickImage, type PickSource } from "../data/pickImage";
import { useSplitPreview } from "../data/useSplitPreview";
import { AmountField } from "./AmountField";
import { formatSize } from "./Attachments";
import { Button } from "./Button";
import { Calendar } from "./Calendar";
import { EditorHeader } from "./EditorHeader";
import { categoryIcon, Icon } from "./Icon";
import { Keypad } from "./Keypad";
import { Notice } from "./Notice";
import { OptionLink, Options } from "./Options";
import { Screen } from "./Screen";
import { SplitPeople } from "./SplitPeople";
import { TextButton } from "./TextButton";
import { TextField } from "./TextField";
import { makeStyles, radius, space, tonesFor, useColors } from "./theme";

const SPLIT_METHODS = [
  { value: "equal", label: "Equally" },
  { value: "exact", label: "Exact amounts" },
  { value: "percentage", label: "Percentages" },
  { value: "shares", label: "Shares" },
] as const satisfies readonly { value: SplitMethod; label: string }[];

const SPLIT_CHIPS: Record<SplitMethod, string> = {
  equal: "Split equally",
  exact: "By amount",
  percentage: "By percent",
  shares: "By shares",
};

const DATE_CHOICES = [
  { value: "today", label: "Today" },
  { value: "yesterday", label: "Yesterday" },
  { value: "other", label: "Another day" },
] as const;

const REPEAT_CHOICES = [
  { value: "none", label: "Doesn't repeat" },
  { value: "once", label: "Once on a later date" },
  { value: "daily", label: "Daily" },
  { value: "weekly", label: "Weekly" },
  { value: "monthly", label: "Monthly" },
  { value: "yearly", label: "Yearly" },
] as const satisfies readonly { value: ExpenseForm["repeat"]; label: string }[];

const RECEIPT_SOURCES: { source: PickSource; title: string }[] = [
  { source: "camera", title: "Take a photo" },
  { source: "library", title: "Choose from photos" },
  { source: "file", title: "Choose a file" },
];

const INPUT_LABELS: Record<InputMethod, string> = {
  exact: "Amount for",
  percentage: "Percent for",
  shares: "Shares for",
};

/** In place of the keys: what a chip, or a line under More, opens. */
type Panel =
  | "paid"
  | "split"
  | "date"
  | "more"
  | "category"
  | "repeat"
  | "notes"
  | "receipt"
  | "reason";
const UNDER_MORE: readonly Panel[] = ["category", "repeat", "notes", "receipt", "reason"];

type Props = {
  title: string;
  /** Which group it is for, under the title. */
  place: string;
  form: ExpenseForm;
  setForm: (update: (form: ExpenseForm) => ExpenseForm) => void;
  context: FormContext;
  /** A person's name to show; "You" for the signed-in person. */
  nameOf: (userId: string) => string;
  /** Their own name and picture, for what stands in for them. */
  faceOf: (userId: string) => { fullName: string; avatarId?: string | null };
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
  /** A receipt to upload once it is saved; leave out where receipts have their own place. */
  receipt?: { image: LocalImage | null; onChange: (image: LocalImage | null) => void };
};

/**
 * The expense form: an amount, what it was for, and who shares it. Everything
 * else is right for most expenses already and one tap away. The shares shown are
 * always the server's, asked for as the form changes.
 */
export function ExpenseEditor(props: Props) {
  const { form, setForm, context, nameOf, faceOf, workspaceId, groupId } = props;
  const { editing = false, notice, setNotice, onSave, onSchedule, onSaveError } = props;
  const styles = useStyles();
  const colors = useColors();
  const [attempted, setAttempted] = useState(false);
  const [saving, setSaving] = useState(false);
  const [panel, setPanel] = useState<Panel | null>(null);
  const [titleFocused, setTitleFocused] = useState(false);
  const scroller = useRef<ScrollViewInstance>(null);
  const chipsTop = useRef(0);
  const inFlight = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // What a chip opens is brought up under the chips; closing it goes back to the amount.
  useEffect(() => {
    const y = panel ? chipsTop.current - space.sm : 0;
    // Once what it opened has its size.
    const timer = setTimeout(() => scroller.current?.scrollTo({ y, animated: true }), 50);
    return () => clearTimeout(timer);
  }, [panel, form.payerMode, form.splitMethod, form.dateChoice, form.repeat]);

  const { currency, me, active, people, today } = context;
  const checked = checkExpenseForm(form, context, { withReason: editing, keepOrder: editing });
  // Only the money decides the shares, so what else is missing doesn't hold them back.
  const money = checkExpenseForm(
    {
      ...form,
      title: "-",
      description: "",
      categoryId: "-",
      repeat: "none",
      dateChoice: "today",
    },
    context,
    { keepOrder: editing },
  );
  const { shares, problem, settle } = useSplitPreview(
    workspaceId,
    groupId,
    money.ok ? ledgerOf(money.body) : null,
  );
  const shareOf = new Map(shares?.shares.map((line) => [line.user_id, line.share]));
  const errors = attempted && !checked.ok ? checked.errors : undefined;
  const splitErrors = checked.ok ? undefined : checked.errors;
  const method = form.splitMethod;
  const tones = tonesFor(people, me);

  function update(patch: Partial<ExpenseForm>) {
    setForm((previous) => ({ ...previous, ...patch }));
  }

  function open(next: Panel | null) {
    Keyboard.dismiss();
    setPanel(next);
  }

  function failed(message: string) {
    setNotice(message);
    AccessibilityInfo.announceForAccessibility(message);
  }

  async function save() {
    if (inFlight.current) return;
    setAttempted(true);
    setNotice(null);
    if (!checked.ok) {
      setPanel(panelWith(checked.errors, form));
      AccessibilityInfo.announceForAccessibility(checked.first);
      return;
    }
    inFlight.current = true;
    setSaving(true);
    try {
      await settle();
      if (!mounted.current) return;
      if (!checked.schedule) await onSave(checked.body, checked.reason);
      else if (onSchedule) await onSchedule(recurringInputOf(checked.body, checked.schedule));
      // Saved: the screen moves on, so the form stays locked.
    } catch (error) {
      if (!mounted.current) return;
      if (!(error instanceof AbortedError)) failed(messageFor(error));
      inFlight.current = false;
      setSaving(false);
      onSaveError?.(error);
    }
  }

  function toggle(id: string) {
    setForm((previous) => {
      const others = previous.included.filter((other) => other !== id);
      return {
        ...previous,
        included: previous.included.includes(id) ? others : [...others, id],
      };
    });
  }

  const chips: { id: Panel; name: string; text: string; wrong: boolean }[] = [
    { id: "paid", name: "Paid by", text: paidText(form, nameOf, shortNames(people.map(nameOf))), wrong: hasPayerError(errors) },
    {
      id: "split",
      name: "Split",
      text: SPLIT_CHIPS[method],
      wrong: method !== "equal" && hasSplitError(errors),
    },
    {
      id: "date",
      name: "Date",
      text: dateText(form, today),
      wrong: !!(errors?.date || errors?.interval || errors?.end),
    },
    {
      id: "more",
      name: "More",
      text: "",
      wrong: !!(errors?.category || errors?.description || errors?.reason),
    },
  ];
  // Those who left are named where they can be taken off, tried or not.
  const gone = form.included.filter((id) => people.includes(id) && !active.has(id));
  const keys = panel === null && !titleFocused;

  return (
    <Screen
      scroller={scroller}
      top={<EditorHeader title={props.title} place={props.place} />}
      bottom={
        <View style={styles.bottom}>
          {keys ? (
            <Keypad
              currency={currency}
              disabled={saving}
              onKey={(key) =>
                setForm((previous) => ({
                  ...previous,
                  amount: pressKey(previous.amount, key, currency),
                }))
              }
              onClear={() => update({ amount: "" })}
            />
          ) : null}
          <Notice message={notice ?? problem} />
          <Button
            title={form.repeat === "none" ? props.saveLabel : "Schedule expense"}
            onPress={() => void save()}
            busy={saving}
          />
        </View>
      }
    >
      <AmountField
        amount={form.amount}
        currency={currency}
        error={errors?.amount}
        editable={!saving}
        onChange={(amount) => update({ amount })}
        onFocus={() => setPanel(null)}
      />
      <View>
        <TextInput
          accessibilityLabel="Title"
          accessibilityHint={errors?.title}
          value={form.title}
          onChangeText={(title) => update({ title })}
          onFocus={() => {
            setTitleFocused(true);
            setPanel(null);
          }}
          onBlur={() => setTitleFocused(false)}
          // maxLength counts UTF-16 units (an emoji is two); the validators count characters.
          maxLength={TITLE_MAX * 2}
          editable={!saving}
          placeholder="What was it for?"
          placeholderTextColor={colors.muted}
          returnKeyType="done"
          style={[styles.title, errors?.title ? styles.wrong : null]}
        />
        <FieldError message={errors?.title} />
      </View>
      <SplitPeople
        people={people.map((id) => ({
          id,
          name: nameOf(id),
          ...faceOf(id),
          included: form.included.includes(id),
          share: shareOf.get(id),
          problem: gone.includes(id) ? splitErrors?.splitPeople[id] : undefined,
        }))}
        tones={tones}
        currency={currency}
        disabled={saving}
        onToggle={toggle}
      />
      {gone.map((id) => (
        <FieldError key={id} message={`${nameOf(id)}: ${splitErrors?.splitPeople[id] ?? ""}`} />
      ))}
      {method === "equal" ? <FieldError message={errors?.split} /> : null}
      <View
        style={styles.chips}
        onLayout={(event) => {
          chipsTop.current = event.nativeEvent.layout.y;
        }}
      >
        {chips.map(({ id, name, text, wrong }) => {
          const on = panel === id || (id === "more" && !!panel && UNDER_MORE.includes(panel));
          return (
            <Pressable
              key={id}
              accessibilityRole="button"
              accessibilityLabel={text ? `${name}, ${text}` : name}
              accessibilityState={{ expanded: on, disabled: saving }}
              disabled={saving}
              onPress={() => open(on ? null : id)}
              style={[styles.chip, on ? styles.chipOn : null, wrong ? styles.wrong : null]}
            >
              <Text style={on ? styles.chipTextOn : styles.chipText} numberOfLines={1}>
                {text || name}
              </Text>
            </Pressable>
          );
        })}
      </View>
      {panel ? (
        <PanelBody
          {...props}
          panel={panel}
          open={open}
          update={update}
          errors={errors}
          splitErrors={splitErrors}
          disabled={saving}
        />
      ) : null}
    </Screen>
  );
}

const hasPayerError = (errors?: FormErrors) =>
  !!errors && (!!errors.payer || Object.keys(errors.payerAmounts).length > 0);
const hasSplitError = (errors?: FormErrors) =>
  !!errors && (!!errors.split || Object.keys(errors.splitPeople).length > 0);

/** Where the first problem can be put right; null for what always shows. */
function panelWith(errors: FormErrors, form: ExpenseForm): Panel | null {
  if (errors.title || errors.amount) return null;
  if (errors.category) return "category";
  if (errors.date || errors.interval || errors.end) {
    return form.repeat === "none" ? "date" : "repeat";
  }
  if (errors.description) return "notes";
  if (hasPayerError(errors)) return "paid";
  if (hasSplitError(errors)) return form.splitMethod === "equal" ? null : "split";
  return errors.reason ? "reason" : null;
}

function paidText(
  form: ExpenseForm,
  nameOf: (userId: string) => string,
  short: (name: string) => string,
): string {
  if (form.payerMode === "me") return "You paid";
  if (form.payerMode === "several") return "Several paid";
  return form.otherPayer ? `${short(nameOf(form.otherPayer))} paid` : "Who paid?";
}

function dateText(form: ExpenseForm, today: string): string {
  if (form.repeat === "once") return formatDay(form.startText);
  if (form.repeat !== "none") return scheduleText(form.repeat, Number(form.intervalText) || 1);
  if (form.dateChoice === "today") return "Today";
  if (form.dateChoice === "yesterday") return "Yesterday";
  return form.dateText ? formatDay(dayOf(form, today)) : "Another day";
}

type PanelProps = Props & {
  panel: Panel;
  open: (panel: Panel | null) => void;
  update: (patch: Partial<ExpenseForm>) => void;
  /** What is wrong, once saving was tried. */
  errors?: FormErrors;
  /** What is wrong with the split now: its sums are worth seeing as they are typed. */
  splitErrors?: FormErrors;
  disabled: boolean;
};

function PanelBody(props: PanelProps) {
  switch (props.panel) {
    case "paid":
      return <PaidPanel {...props} />;
    case "split":
      return <SplitPanel {...props} />;
    case "date":
      return props.form.repeat === "none" ? <DatePanel {...props} /> : <RepeatPanel {...props} />;
    case "more":
      return <MorePanel {...props} />;
    default:
      return <UnderMore {...props} />;
  }
}

function PaidPanel({ form, context, nameOf, update, setForm, open, errors, disabled }: PanelProps) {
  const styles = useStyles();
  const { me, people, active, currency } = context;
  const others = people.filter((id) => id !== me && active.has(id));
  const several = form.payerMode === "several";
  const chosen = several ? "several" : form.payerMode === "me" ? me : form.otherPayer;
  return (
    <View style={styles.panel}>
      <Options
        label="Who paid?"
        value={chosen}
        disabled={disabled}
        options={[
          ...[...(active.has(me) ? [me] : []), ...others].map((id) => ({
            value: id,
            label: nameOf(id),
          })),
          ...(others.length > 0 ? [{ value: "several", label: "Several people" }] : []),
        ]}
        onChange={(id) => {
          if (id === "several") {
            update({ payerMode: "several" });
            return;
          }
          update(id === me ? { payerMode: "me" } : { payerMode: "other", otherPayer: id });
          open(null);
        }}
      />
      {others.length === 0 ? (
        <Text style={styles.muted}>Nobody else is in this group yet.</Text>
      ) : null}
      {several
        ? people.map((id) => (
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
              editable={!disabled}
              placeholder="Leave empty if they paid nothing"
            />
          ))
        : null}
      <FieldError message={errors?.payer} />
    </View>
  );
}

function SplitPanel(props: PanelProps) {
  const { form, context, nameOf, update, setForm, open, errors, splitErrors, disabled } = props;
  const styles = useStyles();
  const { people, active, currency } = context;
  const method = form.splitMethod;
  const present = people.filter((id) => active.has(id));
  const sharing = present.filter((id) => form.included.includes(id));
  const everyone = sharing.length === present.length;
  const filled = method !== "equal" && sharing.every((id) => own(form.inputs[method], id).trim());
  return (
    <View style={styles.panel}>
      <Options
        label="How to split it"
        value={method}
        options={SPLIT_METHODS}
        disabled={disabled}
        onChange={(splitMethod) => {
          update({ splitMethod });
          if (splitMethod === "equal") open(null);
        }}
      />
      {method !== "equal"
        ? sharing.map((id) => (
            <TextField
              key={id}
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
              error={errors?.splitPeople[id]}
              keyboardType={method === "exact" && currency === "JPY" ? "number-pad" : "decimal-pad"}
              maxLength={40}
              editable={!disabled}
            />
          ))
        : null}
      {method !== "equal" ? (
        <FieldError message={filled ? splitErrors?.split : errors?.split} />
      ) : null}
      {present.length > 4 ? (
        <Button
          title={everyone ? "Take everyone out" : "Put everyone in"}
          variant="secondary"
          disabled={disabled}
          onPress={() => update({ included: everyone ? [] : [...form.included.filter((id) => !present.includes(id)), ...present] })}
        />
      ) : null}
    </View>
  );
}

function DatePanel({ form, context, update, open, errors, disabled }: PanelProps) {
  const styles = useStyles();
  const { today } = context;
  return (
    <View style={styles.panel}>
      <Options
        label="Date"
        value={form.dateChoice}
        options={DATE_CHOICES}
        disabled={disabled}
        onChange={(dateChoice) => {
          update({ dateChoice });
          if (dateChoice !== "other") open(null);
        }}
      />
      {form.dateChoice === "other" ? (
        <Calendar
          value={form.dateText}
          today={today}
          min={EARLIEST_DAY}
          max={shiftDay(today, 1)}
          disabled={disabled}
          onPick={(dateText) => {
            update({ dateText });
            open(null);
          }}
        />
      ) : null}
      <FieldError message={form.dateText ? errors?.date : errors?.date && "Pick a day."} />
    </View>
  );
}

function MorePanel({ form, categories, editing, onSchedule, receipt, open, errors }: PanelProps) {
  const category = categories.find((item) => item.id === form.categoryId);
  const repeat = REPEAT_CHOICES.find((choice) => choice.value === form.repeat);
  return (
    <View>
      <OptionLink
        label="Category"
        value={category?.name ?? "Pick one"}
        problem={errors?.category}
        onPress={() => open("category")}
      />
      {onSchedule ? (
        <OptionLink label="Repeat" value={repeat?.label ?? ""} onPress={() => open("repeat")} />
      ) : null}
      {/* A scheduled expense isn't there yet to put a receipt on. */}
      {receipt && form.repeat === "none" ? (
        <OptionLink
          label="Receipt"
          value={receipt.image ? `Added, ${formatSize(receipt.image.size)}` : "Add"}
          onPress={() => open("receipt")}
        />
      ) : null}
      <OptionLink
        label="Notes"
        value={form.description.trim() || "Add"}
        problem={errors?.description}
        onPress={() => open("notes")}
      />
      {editing ? (
        <OptionLink
          label="Reason for the change"
          value={form.reason.trim() || "Add"}
          problem={errors?.reason}
          onPress={() => open("reason")}
        />
      ) : null}
    </View>
  );
}

/** One line of More, opened, with the way back to the others. */
function UnderMore(props: PanelProps) {
  const { panel, form, categories, update, open, errors, disabled } = props;
  const styles = useStyles();
  return (
    <View style={styles.panel}>
      <TextButton title="Done" onPress={() => open("more")} />
      {panel === "category" ? (
        categories.length > 0 ? (
          <Options
            label="Category"
            value={form.categoryId}
            options={categories.map((category) => ({
              value: category.id,
              label: category.name,
              icon: categoryIcon(category.name),
            }))}
            disabled={disabled}
            onChange={(categoryId) => {
              update({ categoryId });
              open(null);
            }}
          />
        ) : (
          <Text style={styles.muted}>No categories to pick from yet.</Text>
        )
      ) : null}
      {panel === "repeat" ? <RepeatPanel {...props} /> : null}
      {panel === "notes" ? (
        <TextField
          label="Notes (optional)"
          value={form.description}
          onChangeText={(description) => update({ description })}
          error={errors?.description}
          multiline
          maxLength={DESCRIPTION_MAX * 2}
          editable={!disabled}
        />
      ) : null}
      {panel === "reason" ? (
        <TextField
          label="Why change it? (optional)"
          value={form.reason}
          onChangeText={(reason) => update({ reason })}
          error={errors?.reason}
          multiline
          maxLength={REASON_MAX * 2}
          editable={!disabled}
          placeholder="Everyone in the group can read this."
        />
      ) : null}
      {panel === "receipt" ? <ReceiptPanel {...props} /> : null}
    </View>
  );
}

function RepeatPanel({ form, context, update, open, errors, disabled }: PanelProps) {
  const styles = useStyles();
  const { today } = context;
  const [ending, setEnding] = useState(form.endText !== "");
  const repeating = form.repeat !== "none" && form.repeat !== "once" ? form.repeat : null;
  const interval = Number(form.intervalText) || 1;
  return (
    <View style={styles.panel}>
      <Options
        label="Repeat"
        value={form.repeat}
        options={REPEAT_CHOICES}
        disabled={disabled}
        onChange={(repeat) => {
          // From today, or tomorrow for a single later day, until another is picked.
          const start = repeat === "once" ? shiftDay(today, 1) : today;
          const kept = form.startText && form.repeat !== "once" && repeat !== "once";
          update({ repeat, startText: repeat === "none" ? "" : kept ? form.startText : start });
          if (repeat === "none") open(null);
        }}
      />
      {repeating ? (
        <View style={styles.stepper}>
          <Step
            label="More often"
            icon="minus"
            off={disabled || interval <= 1}
            onPress={() => update({ intervalText: String(interval - 1) })}
          />
          <Text style={styles.stepText} accessibilityLiveRegion="polite">
            {scheduleText(repeating, interval)}
          </Text>
          <Step
            label="Less often"
            icon="plus"
            off={disabled || interval >= INTERVAL_MAX}
            onPress={() => update({ intervalText: String(interval + 1) })}
          />
        </View>
      ) : null}
      <FieldError message={errors?.interval} />
      {form.repeat !== "none" ? (
        <>
          <Text style={styles.label}>
            {form.repeat === "once" ? "Add it on" : "Starting on"} {formatDay(form.startText)}
          </Text>
          {ending ? null : (
            <Calendar
              value={form.startText}
              today={today}
              min={today}
              max={shiftDay(today, START_AHEAD_DAYS)}
              disabled={disabled}
              onPick={(startText) =>
                update({
                  startText,
                  endText: form.endText && form.endText < startText ? "" : form.endText,
                })
              }
            />
          )}
          <FieldError message={errors?.date} />
        </>
      ) : null}
      {repeating && !ending ? (
        <Button
          title="Add an end date"
          variant="secondary"
          disabled={disabled}
          onPress={() => setEnding(true)}
        />
      ) : null}
      {repeating && ending ? (
        <>
          <Text style={styles.label}>
            {form.endText ? `Until ${formatDay(form.endText)}` : "Until"}
          </Text>
          <Calendar
            value={form.endText}
            today={form.startText || today}
            min={form.startText || today}
            max={LATEST_END}
            disabled={disabled}
            onPick={(endText) => update({ endText })}
          />
          <Button
            title="No end date"
            variant="secondary"
            disabled={disabled}
            onPress={() => {
              update({ endText: "" });
              setEnding(false);
            }}
          />
        </>
      ) : null}
      <FieldError message={errors?.end} />
    </View>
  );
}

function ReceiptPanel({ receipt, open, disabled }: PanelProps) {
  const styles = useStyles();
  const [problem, setProblem] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  if (!receipt) return null;
  const { image, onChange } = receipt;

  async function pick(source: PickSource) {
    if (picking) return;
    setPicking(true);
    setProblem(null);
    try {
      const picked = await pickImage(source);
      if (picked.status === "refused") setProblem(picked.message);
      if (picked.status !== "picked") return;
      onChange(picked.image);
      open("more");
    } catch (error) {
      setProblem(messageFor(error));
    } finally {
      setPicking(false);
    }
  }

  return (
    <View style={styles.panel}>
      <Notice message={problem} />
      {RECEIPT_SOURCES.map(({ source, title }) => (
        <Button
          key={source}
          title={title}
          variant="secondary"
          disabled={disabled || picking}
          onPress={() => void pick(source)}
        />
      ))}
      {image ? (
        <Button
          title="Remove receipt"
          variant="danger"
          disabled={disabled || picking}
          onPress={() => {
            onChange(null);
            open("more");
          }}
        />
      ) : null}
    </View>
  );
}

function Step({
  label,
  icon,
  off,
  onPress,
}: {
  label: string;
  icon: "plus" | "minus";
  off: boolean;
  onPress: () => void;
}) {
  const styles = useStyles();
  const colors = useColors();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: off }}
      disabled={off}
      onPress={onPress}
      style={styles.step}
    >
      <Icon name={icon} color={off ? colors.muted : colors.primary} size={22} weight={2.2} />
    </Pressable>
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
  title: {
    height: 52,
    paddingHorizontal: 16,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 17,
    fontSize: 17,
    fontWeight: "600",
    textAlign: "center",
    color: colors.text,
  },
  wrong: { borderColor: colors.danger },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  chip: {
    flexGrow: 1,
    minHeight: 44,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 8,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 15,
  },
  chipOn: { backgroundColor: colors.button, borderColor: colors.button },
  chipText: { fontSize: 14, fontWeight: "600", color: colors.text },
  chipTextOn: { fontSize: 14, fontWeight: "600", color: colors.onButton },
  panel: { gap: 12 },
  stepper: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  step: { width: 54, height: 50, alignItems: "center", justifyContent: "center" },
  stepText: { fontSize: 16, fontWeight: "600", color: colors.text },
  label: { fontSize: 15, fontWeight: "600", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  error: { fontSize: 14, color: colors.danger, marginTop: 4 },
  bottom: { gap: space.sm, paddingHorizontal: space.lg, paddingTop: space.sm, paddingBottom: 10 },
}));
