import { Text } from "react-native";

import { splitShort } from "../data/money";
import { fonts, makeStyles } from "./theme";

/** An amount shown large, its currency smaller beside it, shrinking to stay on one line. */
export function BigAmount({
  amount,
  currency,
  size = 50,
}: {
  amount: string;
  currency: string;
  size?: number;
}) {
  const styles = useStyles();
  const { code, figure } = splitShort(amount, currency);
  return (
    <Text
      style={[styles.figure, { fontSize: size, lineHeight: size * 1.1 }]}
      accessibilityLabel={`${code} ${figure}`}
      numberOfLines={1}
      adjustsFontSizeToFit
      maxFontSizeMultiplier={1.2}
    >
      <Text style={[styles.code, { fontSize: size * 0.52 }]}>{code} </Text>
      {figure}
    </Text>
  );
}

const useStyles = makeStyles((colors) => ({
  figure: { fontSize: 50, fontFamily: fonts.title, color: colors.text },
  code: { fontSize: 26, fontFamily: fonts.titleMedium },
}));
