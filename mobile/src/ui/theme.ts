import {
  type ImageStyle,
  StyleSheet,
  type TextStyle,
  useColorScheme,
  type ViewStyle,
} from "react-native";

/**
 * The app's colours, light and dark, its fonts and its spacing. A screen builds
 * its styles with `makeStyles`, so they follow the phone's light or dark setting.
 *
 * Five colours per setting make the whole palette, and `paletteFrom` works out the
 * rest. No colour is written anywhere else: another look is a change to these ten.
 */
type Picked = {
  background: string;
  text: string;
  /** The main buttons, links, icons and the open tab. */
  button: string;
  /** Money coming to you. */
  owed: string;
  /** Money you owe. */
  owe: string;
};

const LIGHT: Picked = {
  background: "#FFFFFF",
  text: "#1C1A17",
  button: "#C2410C",
  owed: "#1D6A96",
  owe: "#8C2F6B",
};

const DARK: Picked = {
  background: "#14110F",
  text: "#F7F2ED",
  button: "#FF9A5C",
  owed: "#7CC0EA",
  owe: "#F19BC8",
};

const READABLE = 4.5;

const channels = (hex: string) => [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16));

/** `top` over `under`, at `weight` from 0 to 1. */
function mix(top: string, under: string, weight: number): string {
  const below = channels(under);
  const mixed = channels(top).map((part, i) => Math.round(part * weight + below[i] * (1 - weight)));
  return `#${mixed.map((part) => part.toString(16).padStart(2, "0")).join("")}`.toUpperCase();
}

/** WCAG 2 contrast between two colours. */
function contrast(a: string, b: string): number {
  const [low, high] = [a, b]
    .map((hex) => {
      const [red, green, blue] = channels(hex).map((part) => {
        const value = part / 255;
        return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
    })
    .sort((x, y) => x - y);
  return (high + 0.05) / (low + 0.05);
}

/** Black or white, whichever reads better on a fill. */
function inkOn(fill: string): string {
  const onWhite = contrast("#FFFFFF", fill);
  const onBlack = contrast("#111111", fill);
  if (onWhite >= READABLE && onWhite > onBlack) return "#FFFFFF";
  return onBlack >= READABLE ? "#111111" : "#000000";
}

/** The whole palette from five picked colours, and the red for problems. */
export function paletteFrom(picked: Picked, red: string) {
  const { background, text, button } = picked;
  const surface = mix(text, background, 0.06);
  const readable = (ink: string) => Math.min(contrast(ink, surface), contrast(ink, background));
  let weight = 0.6;
  while (weight < 1 && readable(mix(text, background, weight)) < READABLE + 0.1) weight += 0.04;
  return {
    ...picked,
    onButton: inkOn(button),
    muted: mix(text, background, Math.min(weight, 1)),
    border: mix(text, background, 0.13),
    /** Rows, cards, and what is behind an icon. */
    surface,
    /** Links, icons and the open tab: the button colour where it can be read. */
    primary: readable(button) >= READABLE ? button : text,
    danger: readable(red) >= READABLE ? red : text,
    /** People's colours: the signed-in person's first, then the others in turn. */
    people: [0.62, 0.42, 0.26, 0.14].map((share) => {
      const fill = mix(button, background, share);
      return { fill, ink: inkOn(fill) };
    }),
  };
}

export type Colors = ReturnType<typeof paletteFrom>;

export const palettes = {
  light: paletteFrom(LIGHT, "#B3261E"),
  dark: paletteFrom(DARK, "#FFA79C"),
};

/** Behind a bank's or wallet's logo, in both settings: logos are drawn for white paper. */
export const LOGO_PAPER = { background: "#FFFFFF", text: "#1C1A17" };

/** The knob of a switch, in both settings. */
export const KNOB = "#FFFFFF";

/** Over the screen behind a sheet, in both settings. */
export const SCRIM = "rgba(0, 0, 0, 0.45)";

/** Which of `colors.people` each person shown side by side takes. */
export function tonesFor(userIds: readonly string[], me: string | null): Map<string, number> {
  const tones = new Map<string, number>();
  let others = 0;
  for (const id of userIds) tones.set(id, id === me ? 0 : 1 + (others++ % 3));
  return tones;
}

export const space = { xs: 4, sm: 8, md: 16, lg: 20 };
export const radius = { sm: 12, md: 16, lg: 20 };

/** A stack's headers, on the page's own background. */
export function headerStyle(colors: Colors) {
  return {
    headerBackButtonDisplayMode: "minimal",
    headerShadowVisible: false,
    headerStyle: { backgroundColor: colors.background },
    headerTintColor: colors.primary,
    headerTitleStyle: { fontFamily: fonts.bold, color: colors.text },
    contentStyle: { backgroundColor: colors.background },
  } as const;
}

/** One file per weight, loaded in the root layout under these names. */
export const fonts = {
  regular: "Figtree_400Regular",
  medium: "Figtree_500Medium",
  strong: "Figtree_600SemiBold",
  bold: "Figtree_700Bold",
  title: "Gabarito_600SemiBold",
  titleMedium: "Gabarito_500Medium",
};

const BY_WEIGHT: Record<string, string> = {
  "500": fonts.medium,
  "600": fonts.strong,
  "700": fonts.bold,
};

function withFont(style: object): object {
  if (!("fontSize" in style) || "fontFamily" in style) return style;
  // The weight is in the font file; naming it too makes Android fake a bolder one.
  const { fontWeight, ...rest } = style as { fontWeight?: string; fontSize: number };
  // Large headings are in the title font.
  if (rest.fontSize >= 20 && fontWeight) return { ...rest, fontFamily: fonts.title };
  return { ...rest, fontFamily: BY_WEIGHT[fontWeight ?? ""] ?? fonts.regular };
}

function schemeOf(scheme: ReturnType<typeof useColorScheme>): keyof typeof palettes {
  return scheme === "dark" ? "dark" : "light";
}

export function useColors(): Colors {
  return palettes[schemeOf(useColorScheme())];
}

type NamedStyles = Record<string, ViewStyle | TextStyle | ImageStyle>;

/**
 * A hook giving the styles for the phone's light or dark setting, each built once.
 * Text styles (any with a fontSize) get the app's font in their fontWeight.
 */
export function makeStyles<const T extends NamedStyles>(build: (colors: Colors) => T): () => T {
  const made = new Map<string, T>();
  return function useStyles() {
    const scheme = schemeOf(useColorScheme());
    let styles = made.get(scheme);
    if (!styles) {
      const named = Object.entries(build(palettes[scheme]));
      styles = StyleSheet.create(
        Object.fromEntries(named.map(([name, style]) => [name, withFont(style)])),
      ) as T;
      made.set(scheme, styles);
    }
    return styles;
  };
}
