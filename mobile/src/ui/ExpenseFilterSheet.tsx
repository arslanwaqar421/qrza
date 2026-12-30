import { useCallback, useState } from "react";
import { ScrollView, Text, useWindowDimensions, View } from "react-native";

import { listCategories } from "../api/categories";
import { messageFor } from "../api/errors";
import type { ExpenseFilters } from "../api/expenses";
import { listParticipants } from "../api/participants";
import { formatDay, localToday, shiftDay } from "../data/dates";
import { EARLIEST_DAY } from "../data/expenseForm";
import { type Query, useQuery } from "../data/useQuery";
import { Button } from "./Button";
import { Calendar } from "./Calendar";
import { categoryIcon } from "./Icon";
import { Notice } from "./Notice";
import { OptionLink, Options } from "./Options";
import { Sheet } from "./Sheet";
import { TextButton } from "./TextButton";
import { makeStyles, space } from "./theme";

type Panel = "paid_by" | "category_id" | "from" | "to";

/**
 * Who paid, the category and the date range of a group's expense list. Nothing
 * changes until it is confirmed; closing it drops what was picked. Mount it
 * only while open: the people and categories load then, each on its own.
 */
export function ExpenseFilterSheet({
  workspaceId,
  groupId,
  myId,
  applied,
  onApply,
  onClose,
}: {
  workspaceId: string;
  groupId: string;
  myId: string | null;
  applied: ExpenseFilters;
  onApply: (filters: ExpenseFilters) => void;
  onClose: () => void;
}) {
  const styles = useStyles();
  const { height } = useWindowDimensions();
  const [draft, setDraft] = useState(applied);
  const [panel, setPanel] = useState<Panel | null>(null);
  const people = useQuery(
    useCallback(
      (signal: AbortSignal) => listParticipants(workspaceId, groupId, signal),
      [workspaceId, groupId],
    ),
  );
  const categories = useQuery(
    useCallback((signal: AbortSignal) => listCategories(workspaceId, signal), [workspaceId]),
  );
  const today = localToday();
  const backwards = !!draft.from && !!draft.to && draft.from > draft.to;

  const nameOf = (userId: string, name: string) => (userId === myId ? "You" : name);
  const person = people.data?.find((item) => item.user_id === draft.paid_by);
  const category = categories.data?.find((item) => item.id === draft.category_id);

  function pick(name: Panel, value: string) {
    setDraft((current) => ({ ...current, [name]: value || undefined }));
    setPanel(null);
  }

  return (
    <Sheet title="Filter expenses" open onClose={onClose}>
      <ScrollView style={{ maxHeight: height * 0.7 }}>
        {panel === null ? (
          <View style={styles.panel}>
            <View>
              <OptionLink
                label="Paid by"
                value={
                  draft.paid_by
                    ? person
                      ? nameOf(person.user_id, person.display_name)
                      : "1 person"
                    : "Anyone"
                }
                onPress={() => setPanel("paid_by")}
              />
              <OptionLink
                label="Category"
                value={draft.category_id ? (category?.name ?? "1 category") : "Any"}
                onPress={() => setPanel("category_id")}
              />
              <OptionLink
                label="From"
                value={draft.from ? formatDay(draft.from) : "Any date"}
                onPress={() => setPanel("from")}
              />
              <OptionLink
                label="To"
                value={draft.to ? formatDay(draft.to) : "Any date"}
                onPress={() => setPanel("to")}
              />
            </View>
            <Notice message={backwards ? "The start date is after the end date." : null} />
            <Button title="Show expenses" disabled={backwards} onPress={() => onApply(draft)} />
          </View>
        ) : (
          <View style={styles.panel}>
            <TextButton title="Done" onPress={() => setPanel(null)} />
            {panel === "paid_by" ? (
              <Loaded query={people}>
                <Options
                  label="Paid by"
                  value={draft.paid_by ?? ""}
                  options={[
                    { value: "", label: "Anyone" },
                    ...(people.data ?? []).map((item) => ({
                      value: item.user_id,
                      label: nameOf(item.user_id, item.display_name),
                    })),
                  ]}
                  onChange={(value) => pick("paid_by", value)}
                />
              </Loaded>
            ) : null}
            {panel === "category_id" ? (
              <Loaded query={categories}>
                <Options
                  label="Category"
                  value={draft.category_id ?? ""}
                  options={[
                    { value: "", label: "Any category" },
                    ...(categories.data ?? []).map((item) => ({
                      value: item.id,
                      label: item.name,
                      icon: categoryIcon(item.name),
                    })),
                  ]}
                  onChange={(value) => pick("category_id", value)}
                />
              </Loaded>
            ) : null}
            {panel === "from" || panel === "to" ? (
              <>
                <Calendar
                  key={panel}
                  value={draft[panel] ?? ""}
                  today={today}
                  min={EARLIEST_DAY}
                  max={shiftDay(today, 1)}
                  onPick={(day) => pick(panel, day)}
                />
                <Button title="Any date" variant="secondary" onPress={() => pick(panel, "")} />
              </>
            ) : null}
          </View>
        )}
      </ScrollView>
    </Sheet>
  );
}

/** The options once their list has loaded; until then, why not. */
function Loaded({ query, children }: { query: Query<unknown>; children: React.ReactNode }) {
  const styles = useStyles();
  if (query.data !== undefined) return <>{children}</>;
  if (!query.error || query.loading) return <Text style={styles.muted}>Loading…</Text>;
  return (
    <View style={styles.panel}>
      <Notice message={messageFor(query.error)} />
      <Button title="Try again" variant="secondary" onPress={query.reload} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  panel: { gap: space.sm },
  muted: { fontSize: 15, color: colors.muted },
}));
