import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useCallback, useEffect } from "react";

import { getExpense } from "../../../../../api/expenses";
import { useQuery } from "../../../../../data/useQuery";
import { Loadable } from "../../../../../ui/Loadable";
import { Screen } from "../../../../../ui/Screen";

/**
 * An expense known only by its id (from a notification): finds its group and
 * moves on to the expense screen there.
 */
export default function ExpenseById() {
  const router = useRouter();
  const { workspaceId = "", expenseId = "" } = useLocalSearchParams<{
    workspaceId: string;
    expenseId: string;
  }>();
  const load = useCallback(
    (signal: AbortSignal) => getExpense(workspaceId, expenseId, signal),
    [workspaceId, expenseId],
  );
  const query = useQuery(load);
  const groupId = query.data?.group_id;

  useEffect(() => {
    if (!groupId) return;
    router.replace({
      pathname: "/workspaces/[workspaceId]/groups/[groupId]/expenses/[expenseId]",
      params: { workspaceId, groupId, expenseId },
    });
  }, [groupId, router, workspaceId, expenseId]);

  return (
    <Screen>
      <Stack.Screen options={{ title: "Expense" }} />
      <Loadable
        loading={query.loading || query.data !== undefined}
        error={query.error}
        hasData={false}
        onRetry={query.reload}
      >
        {null}
      </Loadable>
    </Screen>
  );
}
