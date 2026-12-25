import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { Text } from "react-native";

import { type Category, listCategories } from "../../../../../../../../api/categories";
import { ApiError } from "../../../../../../../../api/errors";
import {
  editExpense,
  type Expense,
  type ExpenseInput,
  getExpense,
  whyCantEditExpense,
} from "../../../../../../../../api/expenses";
import { loadGroupWithWorkspace } from "../../../../../../../../api/groups";
import { faces, listParticipants } from "../../../../../../../../api/participants";
import { useSession } from "../../../../../../../../auth/useSession";
import {
  type ExpenseForm,
  type FormContext,
  formFromExpense,
  localToday,
} from "../../../../../../../../data/expenseForm";
import { useQuery } from "../../../../../../../../data/useQuery";
import { EditorHeader } from "../../../../../../../../ui/EditorHeader";
import { ExpenseEditor } from "../../../../../../../../ui/ExpenseEditor";
import { Loadable } from "../../../../../../../../ui/Loadable";
import { Notice } from "../../../../../../../../ui/Notice";
import { Screen } from "../../../../../../../../ui/Screen";
import { makeStyles } from "../../../../../../../../ui/theme";

/**
 * The categories to pick from: the workspace's own, and the expense's category
 * too when it has since been archived, so the form shows what it is filed under.
 */
function categoryOptions(categories: Category[], expense: Expense): Category[] {
  if (categories.some((category) => category.id === expense.category.id)) return categories;
  const name = expense.category.name;
  return [
    ...categories,
    {
      id: expense.category.id,
      name: name === null ? "Uncategorised" : `${name} (archived)`,
      icon: "",
      color: "",
      system: false,
    },
  ];
}

export default function EditExpense() {
  const styles = useStyles();
  const router = useRouter();
  const state = useSession();
  const myId = state.status === "signedIn" ? state.user.id : null;
  const {
    workspaceId = "",
    groupId = "",
    expenseId = "",
  } = useLocalSearchParams<{ workspaceId: string; groupId: string; expenseId: string }>();

  const load = useCallback(
    async (signal: AbortSignal) => {
      const [{ workspace, group }, expense, participants, categories] = await Promise.all([
        loadGroupWithWorkspace(workspaceId, groupId, signal),
        getExpense(workspaceId, expenseId, signal),
        listParticipants(workspaceId, groupId, signal),
        listCategories(workspaceId, signal),
      ]);
      // An expense of another group isn't this group's to edit, even if readable.
      if (expense.group_id !== groupId) throw new ApiError(404, "expense_not_found", null);
      return { workspace, group, expense, participants, categories };
    },
    [workspaceId, groupId, expenseId],
  );
  const query = useQuery(load);
  const data = query.data;
  const expense = data?.expense;

  // What was typed, kept for the revision it was filled from: a newer revision
  // (someone else's edit) fills the form again from what it is now.
  const revisionKey = expense ? `${expense.id}:${expense.revision_no}` : null;
  const [edited, setEdited] = useState<{ key: string; form: ExpenseForm } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const today = localToday();

  const form =
    edited && edited.key === revisionKey
      ? edited.form
      : expense && myId
        ? formFromExpense(expense, myId, today)
        : null;

  const active = (data?.participants ?? []).map((participant) => participant.user_id);
  // Anyone the expense names who has left the group is shown too, so they can be taken off.
  const people = [...active];
  for (const id of [
    ...(expense?.payers.map((payer) => payer.user_id) ?? []),
    ...(expense?.splits.map((line) => line.user_id) ?? []),
  ]) {
    if (!people.includes(id)) people.push(id);
  }

  const names = new Map<string, string>();
  for (const participant of data?.participants ?? []) {
    names.set(participant.user_id, participant.display_name);
  }
  const nameOf = (userId: string) =>
    userId === myId ? "You" : (names.get(userId) ?? "Former participant");

  const faceOf = faces(data?.participants ?? []);

  // The same rule as the expense screen's Edit button.
  const blocked =
    data && expense
      ? whyCantEditExpense(expense, myId, data.workspace, data.group, data.participants)
      : null;

  const setForm = (update: (previous: ExpenseForm) => ExpenseForm) => {
    if (!revisionKey || !form) return;
    setEdited((previous) => ({
      key: revisionKey,
      form: update(previous && previous.key === revisionKey ? previous.form : form),
    }));
  };

  async function save(body: ExpenseInput, reason: string | null) {
    if (!expense) return;
    await editExpense(workspaceId, expense, body, reason);
    router.dismissTo({
      pathname: "/workspaces/[workspaceId]/groups/[groupId]/expenses/[expenseId]",
      params: { workspaceId, groupId, expenseId },
    });
  }

  function saveFailed(error: unknown) {
    // Changed by someone else, no longer changeable, or gone or out of reach:
    // load it as it is now. A newer revision fills the form again.
    if (error instanceof ApiError && [403, 404, 409, 412].includes(error.status)) query.reload();
  }

  const context: FormContext | null =
    data && expense && myId
      ? {
          // The workspace's currency, which the API requires; an expense in
          // another currency is blocked above.
          currency: data.workspace.base_currency,
          me: myId,
          people,
          active: new Set(active),
          today,
        }
      : null;

  const place = data ? `in ${data.group.name}` : "";
  if (expense && !blocked && form && context) {
    return (
      <>
        <Stack.Screen options={{ title: "Edit expense", headerShown: false }} />
        <ExpenseEditor
          // A new revision (someone else's edit) starts the editor afresh, so
          // a split checked against the old one can't be saved over it.
          key={revisionKey}
          title="Edit expense"
          place={place}
          form={form}
          setForm={setForm}
          context={context}
          nameOf={nameOf}
          faceOf={faceOf}
          categories={categoryOptions(data.categories, expense)}
          workspaceId={workspaceId}
          groupId={groupId}
          editing
          saveLabel="Save changes"
          notice={notice}
          setNotice={setNotice}
          onSave={save}
          onSaveError={saveFailed}
        />
      </>
    );
  }
  return (
    <Screen top={<EditorHeader title="Edit expense" place={place} />}>
      <Stack.Screen options={{ title: "Edit expense", headerShown: false }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={data !== undefined}
        onRetry={query.reload}
      >
        <Notice message={notice} />
        <Text style={styles.muted}>{blocked}</Text>
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
}));
