import { Pressable, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { Icon, type IconName } from "./Icon";
import { makeStyles, useColors } from "./theme";

export type TabName = "index" | "groups" | "activity" | "account";

const TABS: { name: TabName; href: TabHref; label: string; icon: IconName }[] = [
  { name: "index", href: "/", label: "Home", icon: "home" },
  { name: "groups", href: "/groups", label: "Groups", icon: "groups" },
  { name: "activity", href: "/activity", label: "Activity", icon: "activity" },
  { name: "account", href: "/account", label: "You", icon: "person" },
];
export type TabHref = "/" | "/groups" | "/activity" | "/account";

type Props = {
  active: TabName;
  onOpen: (href: TabHref) => void;
  /** Left out where the person can't add an expense, such as an archived group. */
  onAdd?: () => void;
};

/** The bar at the bottom of the main screens, with Add in the middle. */
export function TabBar({ active, onOpen, onAdd }: Props) {
  const styles = useStyles();
  const colors = useColors();
  const insets = useSafeAreaInsets();
  const tab = ({ name, href, label, icon }: (typeof TABS)[number]) => {
    const on = name === active;
    return (
      <Pressable
        key={name}
        accessibilityRole="tab"
        accessibilityLabel={label}
        accessibilityState={{ selected: on }}
        onPress={() => onOpen(href)}
        style={({ pressed }) => [styles.tab, pressed ? styles.pressed : null]}
      >
        <Icon name={icon} color={on ? colors.primary : colors.muted} />
        <Text style={on ? styles.labelOn : styles.label} maxFontSizeMultiplier={1.3}>
          {label}
        </Text>
      </Pressable>
    );
  };
  return (
    <View
      style={[styles.bar, { paddingBottom: Math.max(insets.bottom, 8) }]}
      accessibilityRole="tablist"
    >
      {TABS.slice(0, 2).map(tab)}
      {onAdd ? (
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Add expense"
          onPress={onAdd}
          style={({ pressed }) => [styles.add, pressed ? styles.pressed : null]}
        >
          <Icon name="plus" color={colors.onButton} size={28} weight={2.4} />
        </Pressable>
      ) : null}
      {TABS.slice(2).map(tab)}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  bar: {
    flexDirection: "row",
    alignItems: "center",
    paddingTop: 8,
    paddingHorizontal: 10,
    backgroundColor: colors.background,
    borderTopWidth: 1,
    borderTopColor: colors.border,
  },
  tab: { flex: 1, minHeight: 52, alignItems: "center", justifyContent: "center", gap: 3 },
  label: { fontSize: 12, fontWeight: "500", color: colors.muted },
  labelOn: { fontSize: 12, fontWeight: "700", color: colors.primary },
  add: {
    width: 60,
    height: 60,
    marginHorizontal: 6,
    borderRadius: 22,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.button,
  },
  pressed: { opacity: 0.7 },
}));
