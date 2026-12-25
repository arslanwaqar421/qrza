import { useEffect, useState } from "react";
import { Image, Text, View } from "react-native";

import { getPicture } from "../api/pictures";
import { LOGO_PAPER, makeStyles, useColors } from "./theme";

/** "Ayesha Khan" → "AK"; one word gives one letter. */
export function initials(name: string | null | undefined): string {
  const words = (name ?? "").trim().split(/\s+/).filter(Boolean);
  const ends = words.length > 1 ? [words[0], words[words.length - 1]] : words;
  return ends.map((word) => [...word][0].toLocaleUpperCase()).join("") || "?";
}

type Props = {
  name: string | null | undefined;
  /** The picture's id, or nothing to show initials. */
  id: string | null | undefined;
  /** People are round; workspaces and groups are square. */
  kind: "person" | "workspace" | "group";
  size?: number;
  /** The colours behind and of the initials, where people are told apart by colour. */
  tone?: { fill: string; ink: string };
};

/**
 * Someone's profile picture, or a workspace's or group's picture, with initials
 * when there is none, while it loads, or when it can't be loaded. It always
 * stands beside the name, so screen readers skip it.
 */
export function Picture({ name, id, kind, size = 40, tone: given }: Props) {
  const styles = useStyles();
  const colors = useColors();
  const tone = given ?? (kind === "person" ? colors.people[2] : undefined);
  const [loaded, setLoaded] = useState<{ id: string; uri: string } | null>(null);

  useEffect(() => {
    if (!id) return;
    let current = true;
    getPicture(id).then(
      (uri) => {
        if (current) setLoaded({ id, uri });
      },
      () => undefined,
    );
    return () => {
      current = false;
    };
  }, [id]);

  const uri = id && loaded?.id === id ? loaded.uri : null;
  return (
    <View
      style={[
        styles.box,
        { width: size, height: size, borderRadius: kind === "person" ? size / 2 : size / 3 },
        tone ? { backgroundColor: tone.fill } : null,
      ]}
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      aria-hidden
    >
      {uri ? (
        <Image
          testID={`picture-${id}`}
          source={{ uri }}
          // A logo may be wide: show all of it, on white as logos are drawn for.
          resizeMode={kind === "workspace" ? "contain" : "cover"}
          style={[styles.image, kind === "workspace" ? styles.logo : null]}
          onError={() => setLoaded(null)}
        />
      ) : (
        <Text style={[styles.initials, { fontSize: size * 0.36 }, tone ? { color: tone.ink } : null]} allowFontScaling={false}>
          {initials(name)}
        </Text>
      )}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  box: {
    overflow: "hidden",
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.surface,
  },
  image: { width: "100%", height: "100%" },
  logo: { backgroundColor: LOGO_PAPER.background },
  initials: { fontSize: 14, fontWeight: "700", color: colors.primary },
}));
