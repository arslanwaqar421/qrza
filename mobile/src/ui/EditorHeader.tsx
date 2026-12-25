import { useRouter } from "expo-router";
import { Pressable, Text, View } from "react-native";

import { Icon } from "./Icon";
import { makeStyles, useColors } from "./theme";

/** The top of a form that is closed rather than gone back from. */
export function EditorHeader({ title, place }: { title: string; place: string }) {
  const styles = useStyles();
  const colors = useColors();
  const router = useRouter();
  return (
    <View style={styles.header}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Close"
        onPress={() => (router.canGoBack() ? router.back() : router.replace("/"))}
        style={styles.icon}
      >
        <Icon name="close" color={colors.text} weight={2.2} />
      </Pressable>
      <View style={styles.names}>
        <Text style={styles.title} accessibilityRole="header">
          {title}
        </Text>
        {place ? (
          <Text style={styles.place} numberOfLines={1}>
            {place}
          </Text>
        ) : null}
      </View>
      <View style={styles.icon} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  header: { minHeight: 52, flexDirection: "row", alignItems: "center", paddingHorizontal: 12 },
  icon: { width: 44, height: 44, alignItems: "center", justifyContent: "center" },
  names: { flex: 1, alignItems: "center" },
  title: { fontSize: 17, fontWeight: "700", color: colors.text },
  place: { fontSize: 14, color: colors.muted },
}));
