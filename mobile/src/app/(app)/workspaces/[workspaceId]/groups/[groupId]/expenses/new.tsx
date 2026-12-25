import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { Text } from "react-native";

import { listCategories } from "../../../../../../../api/categories";
import { ApiError, NetworkError } from "../../../../../../../api/errors";
import {
  createExpense,
  type ExpenseInput,
  whyCantAddExpense,
} from "../../../../../../../api/expenses";
import { loadGroupWithWorkspace } from "../../../../../../../api/groups";
import { faces, listParticipants } from "../../../../../../../api/participants";
import type { LocalImage } from "../../../../../../../api/files";
import { createRecurring, type RecurringInput } from "../../../../../../../api/recurring";
import { isGuest } from "../../../../../../../api/sharedGroups";
import { useSession } from "../../../../../../../auth/useSession";
import {
  type ExpenseForm,
  type FormContext,
  localToday,
  newExpenseForm,
} from "../../../../../../../data/expenseForm";
import { newIdempotencyKey } from "../../../../../../../data/idempotency";
import { pendingReceipts } from "../../../../../../../data/pendingReceipts";
import { useQuery } from "../../../../../../../data/useQuery";
import { EditorHeader } from "../../../../../../../ui/EditorHeader";
import { ExpenseEditor } from "../../../../../../../ui/ExpenseEditor";
import { Loadable } from "../../../../../../../ui/Loadable";
import { Screen } from "../../../../../../../ui/Screen";
import { makeStyles } from "../../../../../../../ui/theme";

export default function NewExpense() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const { workspaceId = "", groupId = "" } = useLocalSearchParams<{
    workspaceId: string;
    groupId: string;
  }>();

  const load = useCallback(
    async (signal: AbortSignal) => {
      const [{ workspace, group }, participants, categories] = await Promise.all([
        loadGroupWithWorkspace(workspaceId, groupId, signal),
        listParticipants(workspaceId, groupId, signal),
        listCategories(workspaceId, signal),
      ]);
      return { workspace, group, participants, categories };
    },
    [workspaceId, groupId],
  );
  const query = useQuery(load);
  const data = query.data;

  // The form starts once the group has loaded and keeps what was typed when
  // the screen loads again.
  const [edited, setEdited] = useState<ExpenseForm | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<LocalImage | null>(null);
  // One key for every try of this form, edits included: a reply lost to a
  // timeout may hide a saved expense, and the same key then replays it (same
  // details) or is refused as reused (other details), so it is never added
  // twice. A refused request stores nothing, so the key can carry corrections.
  const [idempotencyKey] = useState(() => newIdempotencyKey());

  const people = (data?.participants ?? []).map((participant) => participant.user_id);
  const defaultCategory =
    data?.categories.find((category) => category.system && /^(general|other)$/i.test(category.name)) ??
    data?.categories[0];
  const form = edited ?? (data ? newExpenseForm(people, defaultCategory?.id ?? "") : null);
  const blocked = data
    ? whyCantAddExpense(data.workspace, data.group, data.participants, myId)
    : null;

  const names = new Map<string, string>();
  for (const participant of data?.participants ?? []) {
    names.set(participant.user_id, participant.display_name);
  }
  const nameOf = (userId: string) =>
    userId === myId ? "You" : (names.get(userId) ?? "Former participant");
  const faceOf = faces(data?.participants ?? []);

  const setForm = (update: (previous: ExpenseForm) => ExpenseForm) =>
    setEdited((previous) => {
      const base = previous ?? form;
      return base ? update(base) : previous;
    });

  async function save(body: ExpenseInput) {
    let created;
    try {
      created = await createExpense(workspaceId, groupId, body, idempotencyKey);
    } catch (error) {
      if (error instanceof ApiError && error.code === "idempotency_key_reused") {
        throw new ApiError(error.status, "expense_already_saved", null, [], error.requestId);
      }
      throw error;
    }
    if (receipt) pendingReceipts.hold(created.id, receipt);
    router.replace({
      pathname: "/workspaces/[workspaceId]/groups/[groupId]/expenses/[expenseId]",
      params: { workspaceId, groupId, expenseId: created.id },
    });
  }

  async function schedule(input: RecurringInput) {
    try {
      await createRecurring(workspaceId, groupId, input);
    } catch (error) {
      // No idempotency key here, so say it may have been saved and leave the retry to them.
      if (error instanceof NetworkError) {
        throw new ApiError(0, "recurring_maybe_saved", null);
      }
      throw error;
    }
    router.replace({
      pathname: "/workspaces/[workspaceId]/groups/[groupId]/recurring",
      params: { workspaceId, groupId },
    });
  }

  const context: FormContext | null =
    data && myId
      ? {
          currency: data.workspace.base_currency,
          me: myId,
          people,
          active: new Set(people),
          today: localToday(),
        }
      : null;

  const place = data ? `in ${data.group.name}` : "";
  if (data && !blocked && form && context) {
    return (
      <>
        <Stack.Screen options={{ title: "Add expense", headerShown: false }} />
        <ExpenseEditor
          title="Add expense"
          place={place}
          form={form}
          setForm={setForm}
          context={context}
          nameOf={nameOf}
          faceOf={faceOf}
          categories={data.categories}
          workspaceId={workspaceId}
          groupId={groupId}
          saveLabel="Add expense"
          notice={notice}
          setNotice={setNotice}
          onSave={save}
          // A guest can't reach recurring expenses, so none is offered.
          onSchedule={isGuest(data.workspace) ? undefined : schedule}
          receipt={{ image: receipt, onChange: setReceipt }}
        />
      </>
    );
  }
  return (
    <Screen top={<EditorHeader title="Add expense" place={place} />}>
      <Stack.Screen options={{ title: "Add expense", headerShown: false }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={query.reload}
      >
        <Text style={styles.muted}>{blocked}</Text>
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
}));
