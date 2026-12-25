import { Pressable, Text, useWindowDimensions, View } from "react-native";

import { currencyDecimals } from "../data/expenseForm";
import { Icon } from "./Icon";
import { fonts, makeStyles, useColors } from "./theme";

const KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", ".", "0", "erase"] as const;
const LABELS: Record<string, string> = { ".": "Point", erase: "Erase" };

type Props = {
  currency: string;
  disabled?: boolean;
  onKey: (key: string) => void;
  /** Holding Erase empties the amount. */
  onClear: () => void;
};

/** Big number keys, always in reach, so the phone's keyboard never covers the form. */
export function Keypad({ currency, disabled, onKey, onClear }: Props) {
  const styles = useStyles();
  const colors = useColors();
  // Room for the form above it on a small phone.
  const height = useWindowDimensions().height < 740 ? 46 : 54;
  return (
    <View style={styles.pad}>
      {KEYS.map((key) =>
        key === "." && currencyDecimals(currency) === 0 ? (
          <View key={key} style={[styles.key, { height }]} />
        ) : (
          <Pressable
            key={key}
            accessibilityRole="button"
            accessibilityLabel={LABELS[key] ?? key}
            accessibilityHint={key === "erase" ? "Hold to erase the whole amount" : undefined}
            disabled={disabled}
            onPress={() => onKey(key)}
            onLongPress={key === "erase" ? onClear : undefined}
            style={({ pressed }) => [styles.key, { height }, pressed ? styles.pressed : null]}
          >
            {key === "erase" ? (
              <Icon name="erase" color={colors.text} size={28} />
            ) : (
              <Text style={styles.text} maxFontSizeMultiplier={1.2}>
                {key}
              </Text>
            )}
          </Pressable>
        ),
      )}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  pad: { flexDirection: "row", flexWrap: "wrap" },
  key: { width: "33.33%", alignItems: "center", justifyContent: "center", borderRadius: 17 },
  pressed: { backgroundColor: colors.surface },
  text: { fontSize: 27, fontFamily: fonts.titleMedium, color: colors.text },
}));
