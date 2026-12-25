import { Text, TextInput, View } from "react-native";

import { grouped, typed } from "../data/keypad";
import { fonts, makeStyles, useColors } from "./theme";

type Props = {
  amount: string;
  currency: string;
  error?: string;
  editable: boolean;
  onChange: (amount: string) => void;
  onFocus: () => void;
};

/**
 * The amount, shown large. The keypad below fills it; the field over it takes a
 * hardware keyboard, pasting and screen readers, and never raises the phone's own.
 */
export function AmountField({ amount, currency, error, editable, onChange, onFocus }: Props) {
  const styles = useStyles();
  const colors = useColors();
  const shown = grouped(amount);
  const size = shown.length > 13 ? 30 : shown.length > 9 ? 42 : 58;
  return (
    <View>
      <View>
        <Text
          style={[
            styles.figure,
            { fontSize: size, lineHeight: 66 },
            amount ? null : { color: colors.muted },
          ]}
          numberOfLines={1}
          adjustsFontSizeToFit
          maxFontSizeMultiplier={1}
          accessibilityElementsHidden
          importantForAccessibility="no"
          aria-hidden
        >
          <Text style={styles.code}>{currency} </Text>
          {shown || "0"}
        </Text>
        <TextInput
          accessibilityLabel={`Amount (${currency})`}
          accessibilityHint={error}
          value={shown}
          onChangeText={(text) => onChange(typed(text, amount))}
          onFocus={onFocus}
          showSoftInputOnFocus={false}
          caretHidden
          editable={editable}
          maxLength={40}
          style={styles.field}
        />
      </View>
      {error ? (
        <Text style={styles.error} accessibilityLiveRegion="polite">
          {error}
        </Text>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  figure: { fontSize: 58, fontFamily: fonts.title, color: colors.text, textAlign: "center" },
  code: { fontSize: 27, fontFamily: fonts.titleMedium },
  field: {
    position: "absolute",
    top: 0,
    right: 0,
    bottom: 0,
    left: 0,
    fontSize: 27,
    color: "transparent",
    textAlign: "center",
  },
  error: { fontSize: 14, color: colors.danger, textAlign: "center" },
}));
