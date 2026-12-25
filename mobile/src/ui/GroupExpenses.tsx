import { useRouter } from "expo-router";
import { useCallback, useRef, useState } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { AbortedError, messageFor } from "../api/errors";
import {
  EXPENSE_PAGE_LIMIT,
  EXPENSE_PAGE_MAX,
  type ExpenseSummary,
  listGroupExpenses,
} from "../api/expenses";
import type { CursorPage } from "../api/paging";
import { dayHeading, localToday } from "../data/dates";
import { groupByDay, myPart, whoPaid } from "../data/expenseText";
import { useQuery } from "../data/useQuery";
import { useScreenFocus } from "../data/useScreenFocus";
import { Button } from "./Button";
import { categoryIcon } from "./Icon";
import { Loadable } from "./Loadable";
import { MoneyRow, Tile } from "./MoneyRow";
import { Notice } from "./Notice";
import { makeStyles, space } from "./theme";

/** Items of later pages, kept with the first page they follow. */
type MorePages = {
  first: CursorPage<ExpenseSummary>;
  items: ExpenseSummary[];
  next: string | null;
};

/**
 * The group's expenses, newest first, a page at a time. They load on their own,
 * so a failure here keeps the rest of the group shown.
 */
export function GroupExpenses({
  workspaceId,
  groupId,
  myId,
  canAdd,
}: {
  workspaceId: string;
  groupId: string;
  myId: string | null;
  /** Whether the empty list says how to add the first one. */
  canAdd: boolean;
}) {
  const styles = useStyles();
  const router = useRouter();
  // How many rows "Load more" has brought in, so coming back to the screen
  // reloads them in one request (up to the API's largest page) instead of
  // dropping them.
  const loaded = useRef({ key: "", count: EXPENSE_PAGE_LIMIT });
  const key = `${workspaceId}/${groupId}`;
  const load = useCallback(
    (signal: AbortSignal) => {
      const limit = loaded.current.key === key ? loaded.current.count : EXPENSE_PAGE_LIMIT;
      return listGroupExpenses(workspaceId, groupId, signal, null, limit);
    },
    [workspaceId, groupId, key],
  );
  const query = useQuery(load);
  const [more, setMore] = useState<MorePages | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const moreRequest = useRef<AbortController | null>(null);

  // A "Load more" still running when the screen leaves is cancelled.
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
  // Pages loaded after an earlier first page are dropped when it reloads.
  const extra = first && more?.first === first ? more : null;
  const next = extra ? extra.next : (first?.next_cursor ?? null);
  const items: ExpenseSummary[] = [];
  const seen = new Set<string>();
  // Never show one twice, whatever the pages hold.
  for (const expense of [...(first?.data ?? []), ...(extra?.items ?? [])]) {
    if (seen.has(expense.id)) continue;
    seen.add(expense.id);
    items.push(expense);
  }

  async function loadMore() {
    if (inFlight.current || !first || next === null) return;
    const cursor = next;
    const controller = new AbortController();
    moreRequest.current = controller;
    inFlight.current = true;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await listGroupExpenses(workspaceId, groupId, controller.signal, cursor);
      if (controller.signal.aborted) return;
      loaded.current = {
        key,
        count: Math.min(
          EXPENSE_PAGE_MAX,
          Math.max(EXPENSE_PAGE_LIMIT, items.length + page.data.length),
        ),
      };
      setMore({ first, items: [...(extra?.items ?? []), ...page.data], next: page.next_cursor });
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

  const today = localToday();
  return (
    <Loadable
      loading={query.loading}
      error={query.error}
      hasData={first !== undefined}
      onRetry={query.reload}
    >
      {first && items.length === 0 ? (
        <Text style={styles.muted}>
          {canAdd ? "No expenses yet. Tap + to add the first one." : "No expenses yet."}
        </Text>
      ) : null}
      {groupByDay(items).map(({ day, items: expenses }) => (
        <View key={day}>
          <Text style={styles.day} accessibilityRole="header">
            {dayHeading(day, today)}
          </Text>
          {expenses.map((expense) => (
            <MoneyRow
              key={expense.id}
              leading={<Tile icon={categoryIcon(expense.category.name)} />}
              title={expense.title}
              subtitle={whoPaid(expense, myId)}
              {...myPart(expense)}
              onPress={() =>
                router.push({
                  pathname: "/workspaces/[workspaceId]/groups/[groupId]/expenses/[expenseId]",
                  params: { workspaceId, groupId, expenseId: expense.id },
                })
              }
            />
          ))}
        </View>
      ))}
      <Notice message={moreError} />
      {next !== null ? (
        <Button title="Load more" variant="secondary" onPress={loadMore} busy={loadingMore} />
      ) : null}
    </Loadable>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
  day: { fontSize: 14, fontWeight: "600", color: colors.muted, marginTop: space.xs },
}));
