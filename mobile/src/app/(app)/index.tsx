import { Link, Stack, useRouter } from "expo-router";
import { StyleSheet, Text, View } from "react-native";

import { listWorkspaces, ROLE_LABELS } from "../../api/workspaces";
import { useSession } from "../../auth/useSession";
import { useQuery } from "../../data/useQuery";
import { Button } from "../../ui/Button";
import { Loadable } from "../../ui/Loadable";
import { Row } from "../../ui/Row";
import { Screen } from "../../ui/Screen";
import { colors, space } from "../../ui/theme";

export default function Home() {
  const router = useRouter();
  const state = useSession();
  const name = state.status === "signedIn" ? state.user.display_name : "";
  const workspaces = useQuery(listWorkspaces);
  const items = workspaces.data ?? [];

  return (
    <Screen>
      <Stack.Screen
        options={{
          title: "QRZA",
          headerRight: () => (
            <Link href="/account" style={styles.headerLink}>
              Account
            </Link>
          ),
        }}
      />
      <Text style={styles.title}>Salaam, {name}</Text>
      <Text style={styles.heading}>Your workspaces</Text>
      <Loadable
        loading={workspaces.loading}
        error={workspaces.error}
        hasData={workspaces.data !== undefined}
        onRetry={workspaces.reload}
      >
        <View style={styles.list}>
          {items.length === 0 ? (
            <Text style={styles.muted}>No workspaces yet. Create one to start sharing expenses.</Text>
          ) : (
            items.map((workspace) => (
              <Row
                key={workspace.id}
                title={workspace.name}
                subtitle={workspace.status === "archived" ? "Archived" : workspace.base_currency}
                detail={ROLE_LABELS[workspace.role]}
                onPress={() =>
                  router.push({
                    pathname: "/workspaces/[workspaceId]",
                    params: { workspaceId: workspace.id },
                  })
                }
              />
            ))
          )}
        </View>
      </Loadable>
      <Button title="New workspace" onPress={() => router.push("/workspaces/new")} />
      <Button title="Join with a code" variant="secondary" onPress={() => router.push("/join")} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text },
  muted: { fontSize: 15, color: colors.muted },
  list: { gap: space.xs },
  headerLink: { fontSize: 16, color: colors.primary, padding: space.xs },
});
