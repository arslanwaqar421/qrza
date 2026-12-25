import { Pressable, Text, View } from "react-native";

import { makeStyles } from "./theme";

type Props<T extends string> = {
  names: readonly T[];
  value: T;
  onChange: (name: T) => void;
};

/** Words in a row that switch what is listed under them. */
export function Tabs<T extends string>({ names, value, onChange }: Props<T>) {
  const styles = useStyles();
  return (
    <View style={styles.row} accessibilityRole="tablist">
      {names.map((name) => {
        const on = name === value;
        return (
          <Pressable
            key={name}
            accessibilityRole="tab"
            accessibilityLabel={name}
            accessibilityState={{ selected: on }}
            onPress={() => onChange(name)}
            style={[styles.tab, on ? styles.on : null]}
          >
            <Text style={on ? styles.textOn : styles.text}>{name}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  row: { flexDirection: "row", gap: 22, borderBottomWidth: 1, borderBottomColor: colors.border },
  tab: { minHeight: 44, justifyContent: "center", marginBottom: -1, borderBottomWidth: 3, borderBottomColor: "transparent" },
  on: { borderBottomColor: colors.primary },
  text: { fontSize: 16, fontWeight: "700", color: colors.muted },
  textOn: { fontSize: 16, fontWeight: "700", color: colors.text },
}));
