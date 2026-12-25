import { Pressable, Text } from "react-native";

import { makeStyles } from "./theme";

/** A quiet action in words, beside a heading. */
export function TextButton({ title, onPress }: { title: string; onPress: () => void }) {
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="button"
      onPress={onPress}
      hitSlop={8}
      style={({ pressed }) => [styles.box, pressed ? styles.pressed : null]}
    >
      <Text style={styles.text}>{title}</Text>
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { minHeight: 44, justifyContent: "center" },
  pressed: { opacity: 0.6 },
  text: { fontSize: 15, fontWeight: "700", color: colors.primary },
}));
