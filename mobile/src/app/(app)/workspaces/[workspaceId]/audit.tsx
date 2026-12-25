import { Stack, useLocalSearchParams } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, StyleSheet, Text, View } from "react-native";

import {
  auditActorName,
  type AuditEvent,
  type AuditFilters,
  canReadAuditLog,
  listAuditEvents,
  periodFilters,
} from "../../../../api/audit";
import { AbortedError, messageFor } from "../../../../api/errors";
import { type Group, listGroups } from "../../../../api/groups";
import { listMembers } from "../../../../api/members";
import type { CursorPage } from "../../../../api/paging";
import { getWorkspace } from "../../../../api/workspaces";
import { useSession } from "../../../../auth/useSession";
import { formatMoment } from "../../../../data/dates";
import { dateError, localToday } from "../../../../data/expenseForm";
import { useQuery } from "../../../../data/useQuery";
import { useScreenFocus } from "../../../../data/useScreenFocus";
import { Button } from "../../../../ui/Button";
import { Choice } from "../../../../ui/Choice";
import { Loadable } from "../../../../ui/Loadable";
import { Notice } from "../../../../ui/Notice";
import { Row } from "../../../../ui/Row";
import { TextButton } from "../../../../ui/TextButton";
import { Screen } from "../../../../ui/Screen";
import { TextField } from "../../../../ui/TextField";
import { makeStyles, space } from "../../../../ui/theme";

const ENTITY_OPTIONS = [
  { value: "", label: "Anything" },
  { value: "expense", label: "Expenses" },
  { value: "settlement", label: "Payments" },
  { value: "debt", label: "Debts" },
  { value: "group", label: "Groups" },
  { value: "participant", label: "Group people" },
  { value: "member", label: "Members" },
  { value: "invitation", label: "Workspace invitations" },
  { value: "group_invitation", label: "Group invitations" },
  { value: "ownership_transfer", label: "Ownership" },
  { value: "payment_account", label: "Payment accounts" },
  { value: "workspace", label: "Workspace" },
];

/** The workspace's audit log, newest first, for its Owner and Admins. */
export default function AuditLogScreen() {
  const styles = useStyles();
  const { workspaceId = "" } = useLocalSearchParams<{ workspaceId: string }>();
  const load = useCallback(
    (signal: AbortSignal) => getWorkspace(workspaceId, signal),
    [workspaceId],
  );
  const query = useQuery(load);
  const workspace = query.data;

  return (
    <Screen>
      <Stack.Screen options={{ title: "Audit log" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={workspace !== undefined}
        onRetry={query.reload}
      >
        {workspace ? (
          canReadAuditLog(workspace) ? (
            <AuditLog key={workspace.id} workspaceId={workspace.id} />
          ) : (
            <Text style={styles.muted}>
              Only the workspace Owner and Admins can read the audit log.
            </Text>
          )
        ) : null}
      </Loadable>
    </Screen>
  );
}

type Draft = { who: string; what: string; group: string; from: string; to: string };

const NO_DRAFT: Draft = { who: "", what: "", group: "", from: "", to: "" };

/** The filters in use. `version` changes on every Apply and Clear, to start the list afresh. */
type Applied = { filters: AuditFilters; version: number };

function AuditLog({ workspaceId }: { workspaceId: string }) {
  const styles = useStyles();
  // Names for the filters and the events load on their own: without them the log still shows.
  const loadMembers = useCallback(
    (signal: AbortSignal) => listMembers(workspaceId, signal),
    [workspaceId],
  );
  const loadGroups = useCallback(
    (signal: AbortSignal) => listGroups(workspaceId, signal),
    [workspaceId],
  );
  const members = useQuery(loadMembers).data;
  const groups = useQuery(loadGroups).data;
  const [applied, setApplied] = useState<Applied>({ filters: {}, version: 0 });

  function apply(filters: AuditFilters) {
    setApplied((last) => ({ filters, version: last.version + 1 }));
  }

  return (
    <>
      <Text style={styles.muted}>
        This log covers the workspace and the groups you take part in. Account numbers, tokens and
        email addresses are masked.
      </Text>
      <Filters
        members={members}
        groups={groups}
        active={Object.keys(applied.filters).length > 0}
        onApply={apply}
      />
      {/* A new key drops the old pages and cancels whatever was still loading for them. */}
      <Events
        key={applied.version}
        workspaceId={workspaceId}
        filters={applied.filters}
        groups={groups}
      />
    </>
  );
}

function Filters({
  members,
  groups,
  active,
  onApply,
}: {
  members: { id: string; display_name: string }[] | undefined;
  groups: Group[] | undefined;
  active: boolean;
  onApply: (filters: AuditFilters) => void;
}) {
  const styles = useStyles();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Draft>(NO_DRAFT);
  const [errors, setErrors] = useState<{ from?: string; to?: string }>({});

  function set(changes: Partial<Draft>) {
    setDraft((last) => ({ ...last, ...changes }));
  }

  function apply() {
    const from = draft.from.trim();
    const to = draft.to.trim();
    const today = localToday();
    const found = {
      from: from ? dateError(from, today) : undefined,
      to: to ? dateError(to, today) : undefined,
    };
    // Both are valid YYYY-MM-DD days here, so they compare as text.
    if (from && to && !found.from && !found.to && to < from) {
      found.to = "The To date can't be before the From date.";
    }
    setErrors(found);
    const problem = found.from ?? found.to;
    if (problem) {
      AccessibilityInfo.announceForAccessibility(problem);
      return;
    }
    const filters: AuditFilters = { ...periodFilters(from, to) };
    if (draft.who) filters.actor_id = draft.who;
    if (draft.what) filters.entity_type = draft.what;
    if (draft.group) filters.group_id = draft.group;
    onApply(filters);
  }

  function clear() {
    setDraft(NO_DRAFT);
    setErrors({});
    onApply({});
  }

  return (
    <View style={styles.filters}>
      <Row
        title="Filters"
        detail={active ? "On" : undefined}
        accessibilityLabel={active ? "Filters, on" : "Filters"}
        accessibilityState={{ expanded: open }}
        onPress={() => setOpen((was) => !was)}
      />
      {open ? (
        <View style={styles.form}>
          {members ? (
            <Choice
              label="Who"
              options={[
                { value: "", label: "Anyone" },
                ...members.map((member) => ({
                  value: member.id,
                  label:
                    member.id === myId ? `${member.display_name} (you)` : member.display_name,
                })),
              ]}
              value={draft.who}
              onChange={(who) => set({ who })}
            />
          ) : null}
          <Choice
            label="What"
            options={ENTITY_OPTIONS}
            value={draft.what}
            onChange={(what) => set({ what })}
          />
          {groups ? (
            <Choice
              label="Group"
              options={[
                { value: "", label: "Any" },
                ...groups.map((group) => ({ value: group.id, label: group.name })),
              ]}
              value={draft.group}
              onChange={(group) => set({ group })}
            />
          ) : null}
          <TextField
            label="From"
            placeholder="YYYY-MM-DD"
            value={draft.from}
            error={errors.from}
            onChangeText={(from) => set({ from })}
            autoCorrect={false}
          />
          <TextField
            label="To"
            placeholder="YYYY-MM-DD"
            value={draft.to}
            error={errors.to}
            onChangeText={(to) => set({ to })}
            autoCorrect={false}
          />
          <Button title="Apply" onPress={apply} />
          <Button title="Clear" variant="secondary" onPress={clear} />
        </View>
      ) : null}
    </View>
  );
}

/** Older pages, kept with the first page they follow. */
type Older = { first: CursorPage<AuditEvent>; items: AuditEvent[]; next: string | null };

function Events({
  workspaceId,
  filters,
  groups,
}: {
  workspaceId: string;
  filters: AuditFilters;
  groups: Group[] | undefined;
}) {
  const styles = useStyles();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const load = useCallback(
    (signal: AbortSignal) => listAuditEvents(workspaceId, filters, null, signal),
    [workspaceId, filters],
  );
  const query = useQuery(load);
  const [older, setOlder] = useState<Older | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const moreRequest = useRef<AbortController | null>(null);

  // An "Older" load still running when the screen leaves, or the filters change, is cancelled.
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
  // Older pages loaded after an earlier first page are dropped when it reloads.
  const extra = first && older?.first === first ? older : null;
  const next = extra ? extra.next : (first?.next_cursor ?? null);
  const events: AuditEvent[] = [];
  const seen = new Set<string>();
  // Never show one twice, whatever the pages hold.
  for (const event of [...(first?.data ?? []), ...(extra?.items ?? [])]) {
    if (seen.has(event.id)) continue;
    seen.add(event.id);
    events.push(event);
  }
  const groupNames = new Map((groups ?? []).map((group) => [group.id, group.name]));

  async function loadOlder() {
    if (inFlight.current || !first || next === null) return;
    const controller = new AbortController();
    moreRequest.current = controller;
    inFlight.current = true;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await listAuditEvents(workspaceId, filters, next, controller.signal);
      if (controller.signal.aborted) return;
      setOlder({ first, items: [...(extra?.items ?? []), ...page.data], next: page.next_cursor });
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
    <Loadable
      loading={query.loading}
      error={query.error}
      hasData={first !== undefined}
      onRetry={query.reload}
    >
      {first && events.length === 0 ? (
        <Text style={styles.muted}>
          {Object.keys(filters).length > 0
            ? "No events match."
            : "Nothing has been recorded yet."}
        </Text>
      ) : null}
      {events.length > 0 ? (
        <View>
          {events.map((event) => (
            <Event
              key={event.id}
              event={event}
              myId={myId}
              group={
                event.group_id === null ? null : (groupNames.get(event.group_id) ?? "a group")
              }
            />
          ))}
        </View>
      ) : null}
      <Notice message={moreError} />
      {next !== null ? (
        <Button title="Show older" variant="secondary" onPress={() => void loadOlder()} busy={loadingMore} />
      ) : null}
    </Loadable>
  );
}

/** One recorded value as plain text. */
function plain(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value);
}

function Recorded({ title, values }: { title: string; values: Record<string, unknown> }) {
  const styles = useStyles();
  return (
    <View accessible>
      <Text style={styles.label}>{title}</Text>
      <Text style={styles.value}>
        {Object.entries(values)
          .map(([name, value]) => `${name}: ${plain(value)}`)
          .join("\n")}
      </Text>
    </View>
  );
}

function Event({
  event,
  myId,
  group,
}: {
  event: AuditEvent;
  myId: string | null;
  group: string | null;
}) {
  const styles = useStyles();
  const [open, setOpen] = useState(false);
  const meta = [auditActorName(event, myId), formatMoment(event.created_at), group]
    .filter(Boolean)
    .join(" · ");
  return (
    <View style={styles.item}>
      {/* Read as one item; "What changed" stays a control of its own. */}
      <View style={styles.text} accessible>
        <Text style={styles.summary}>{event.summary}</Text>
        <Text style={styles.meta}>{meta}</Text>
      </View>
      {event.before !== null || event.after !== null ? (
        <>
          <TextButton
            title={open ? "Hide what changed" : "What changed"}
            accessibilityLabel="What changed"
            accessibilityHint={event.summary}
            accessibilityState={{ expanded: open }}
            onPress={() => setOpen((was) => !was)}
          />
          {open ? (
            <View style={styles.changes}>
              {event.before !== null ? <Recorded title="Before" values={event.before} /> : null}
              {event.after !== null ? <Recorded title="After" values={event.after} /> : null}
            </View>
          ) : null}
        </>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
  filters: { gap: space.xs },
  form: { gap: space.md },
  item: {
    gap: space.xs,
    paddingVertical: 10,
    borderBottomWidth: StyleSheet.hairlineWidth,
    borderBottomColor: colors.border,
  },
  text: { gap: 2 },
  summary: { fontSize: 16, color: colors.text },
  meta: { fontSize: 13, color: colors.muted },
  changes: { gap: space.xs },
  label: { fontSize: 14, fontWeight: "600", color: colors.text },
  value: { fontSize: 14, color: colors.text },
}));
