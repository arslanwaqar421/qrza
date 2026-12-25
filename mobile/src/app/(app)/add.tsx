import { useRouter } from "expo-router";
import { useEffect } from "react";
import { ActivityIndicator, Text, View } from "react-native";

import { canAddTo, getHome, type HomeGroup } from "../../api/home";
import { groupPlace } from "../../data/home";
import { useQuery } from "../../data/useQuery";
import { Button } from "../../ui/Button";
import { Loadable } from "../../ui/Loadable";
import { GroupTile } from "../../ui/MoneyRow";
import { Row } from "../../ui/Row";
import { Screen } from "../../ui/Screen";
import { makeStyles, space } from "../../ui/theme";

const editorFor = (group: HomeGroup) =>
  ({
    pathname: "/workspaces/[workspaceId]/groups/[groupId]/expenses/new",
    params: { workspaceId: group.workspace_id, groupId: group.group_id },
  }) as const;

/** Which group a new expense is for, the last used first: asked only when there is a choice. */
export default function AddExpense() {
  const styles = useStyles();
  const router = useRouter();
  const query = useQuery(getHome);
  const groups = query.data?.groups.filter(canAddTo);
  const only = groups?.length === 1 ? groups[0] : null;

  useEffect(() => {
    if (only) router.replace(editorFor(only));
  }, [only, router]);

  return (
    <Screen>
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {only ? (
          <ActivityIndicator accessibilityLabel="Loading" />
        ) : groups?.length ? (
          <>
            <Text style={styles.heading} accessibilityRole="header">
              Which group is it for?
            </Text>
            <View style={styles.list}>
              {groups.map((group) => (
                <Row
                  key={group.group_id}
                  leading={<GroupTile name={group.group_name} imageId={group.image_id} />}
                  title={group.group_name}
                  subtitle={groupPlace(group)}
                  onPress={() => router.replace(editorFor(group))}
                />
              ))}
            </View>
          </>
        ) : (
          <>
            <Text style={styles.muted}>
              Expenses are shared in a group. Start one for a trip, a flat or a shared bill.
            </Text>
            <Button title="New group" onPress={() => router.replace("/new-group")} />
          </>
        )}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  heading: { fontSize: 22, fontWeight: "600", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.sm },
}));
