import { Image, type ImageSourcePropType, Text, View } from "react-native";

import { LOGO_PAPER, makeStyles } from "./theme";

/** Where each came from is in assets/providers/SOURCES.md. */
const LOGOS: Readonly<Record<string, ImageSourcePropType>> = {
  abl: require("../../assets/providers/abl.png"),
  alfalah: require("../../assets/providers/alfalah.png"),
  askari: require("../../assets/providers/askari.png"),
  bankislami: require("../../assets/providers/bankislami.png"),
  easypaisa: require("../../assets/providers/easypaisa.png"),
  faysal: require("../../assets/providers/faysal.png"),
  hbl: require("../../assets/providers/hbl.png"),
  hmb: require("../../assets/providers/hmb.png"),
  jazzcash: require("../../assets/providers/jazzcash.png"),
  mcb: require("../../assets/providers/mcb.png"),
  meezan: require("../../assets/providers/meezan.png"),
  scb: require("../../assets/providers/scb.png"),
  silk: require("../../assets/providers/silk.png"),
  soneri: require("../../assets/providers/soneri.png"),
  ubl: require("../../assets/providers/ubl.png"),
};

/** What the others are commonly called, short enough for the logo's place. */
const SHORT_NAMES: Readonly<Record<string, string>> = {
  bahl: "BAHL",
  dib: "DIB",
  js: "JS",
  nayapay: "NayaPay",
  nbp: "NBP",
  sadapay: "SadaPay",
};

/** The text in place of a logo: the usual short name, or the name's first letters. */
function shortName(provider: { code: string; name: string }): string {
  return (
    SHORT_NAMES[provider.code] ??
    provider.name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 4)
      .map((word) => [...word][0].toUpperCase())
      .join("")
  );
}

/** A bank's or wallet's logo, or its short name where we have none. Its full name stands beside it. */
export function ProviderLogo({ provider }: { provider: { code: string; name: string } }) {
  const styles = useStyles();
  const logo = LOGOS[provider.code];
  return (
    <View
      style={styles.tile}
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      aria-hidden
    >
      {logo ? (
        <Image source={logo} resizeMode="contain" style={styles.image} />
      ) : (
        <Text style={styles.name} allowFontScaling={false} numberOfLines={1}>
          {shortName(provider)}
        </Text>
      )}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  tile: {
    width: 64,
    height: 32,
    overflow: "hidden",
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 6,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: LOGO_PAPER.background,
  },
  image: { width: "100%", height: "100%" },
  name: { fontSize: 12, fontWeight: "600", color: LOGO_PAPER.text },
}));
