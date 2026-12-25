import { Stack, useRouter } from "expo-router";
import { useEffect } from "react";
import { ActivityIndicator, Text, View } from "react-native";

import { listMyWorkspaces, type MyWorkspace } from "../../api/profile";
import { useQuery } from "../../data/useQuery";
import { Button } from "../../ui/Button";
import { Loadable } from "../../ui/Loadable";
import { Picture } from "../../ui/Picture";
import { Row } from "../../ui/Row";
import { Screen } from "../../ui/Screen";
import { makeStyles, space } from "../../ui/theme";

const canStart = (workspace: MyWorkspace) =>
  workspace.status === "active" && workspace.role !== "viewer";

/** Which workspace a new group goes in: asked only when there is a choice. */
export default function NewGroupIn() {
  const styles = useStyles();
  const router = useRouter();
  const query = useQuery(listMyWorkspaces);
  const places = query.data?.filter(canStart);
  const only = places?.length === 1 ? places[0].id : null;

  useEffect(() => {
    if (only) {
      router.replace({
        pathname: "/workspaces/[workspaceId]/groups/new",
        params: { workspaceId: only },
      });
    }
  }, [only, router]);

  return (
    <Screen>
      <Stack.Screen options={{ title: "New group" }} />
      <Loadable
        loading={query.loading}
        error={query.error}
        hasData={query.data !== undefined}
        onRetry={query.reload}
      >
        {only ? (
          <ActivityIndicator accessibilityLabel="Loading" />
        ) : places?.length ? (
          <>
            <Text style={styles.muted}>Where should the group go?</Text>
            <View style={styles.list}>
              {places.map((workspace) => (
                <Row
                  key={workspace.id}
                  leading={
                    <Picture name={workspace.name} id={workspace.logo_id} kind="workspace" />
                  }
                  title={workspace.name}
                  detail={workspace.base_currency}
                  onPress={() =>
                    router.replace({
                      pathname: "/workspaces/[workspaceId]/groups/new",
                      params: { workspaceId: workspace.id },
                    })
                  }
                />
              ))}
            </View>
          </>
        ) : (
          <>
            <Text style={styles.muted}>A group lives in a workspace. Create one first.</Text>
            <Button title="New workspace" onPress={() => router.replace("/workspaces/new")} />
          </>
        )}
      </Loadable>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
}));
