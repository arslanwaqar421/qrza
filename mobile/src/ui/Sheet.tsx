import type { ReactNode } from "react";
import { Modal, Pressable, Text, View } from "react-native";
import { SafeAreaProvider, SafeAreaView } from "react-native-safe-area-context";

import { makeStyles, SCRIM, space } from "./theme";

type Props = {
  title: string;
  open: boolean;
  onClose: () => void;
  children: ReactNode;
};

/** A card that rises over the screen; tapping beside it, or Back, closes it. */
export function Sheet({ title, open, onClose, children }: Props) {
  const styles = useStyles();
  if (!open) return null;
  return (
    <Modal transparent animationType="slide" onRequestClose={onClose}>
      <SafeAreaProvider>
        <Pressable
          style={styles.outside}
          accessibilityRole="button"
          accessibilityLabel="Close"
          onPress={onClose}
        />
        <SafeAreaView
          edges={["bottom", "left", "right"]}
          style={styles.card}
          accessibilityViewIsModal
          testID="sheet"
        >
          <Text style={styles.title} accessibilityRole="header">
            {title}
          </Text>
          <View>{children}</View>
        </SafeAreaView>
      </SafeAreaProvider>
    </Modal>
  );
}

/** One thing to do in a sheet. */
export function SheetAction({
  title,
  onPress,
  danger = false,
  disabled = false,
  note,
}: {
  title: string;
  onPress: () => void;
  danger?: boolean;
  disabled?: boolean;
  /** Why it can't be done, or what it means. */
  note?: string;
}) {
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={title}
      accessibilityHint={note}
      accessibilityState={{ disabled }}
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [styles.action, pressed ? styles.pressed : null]}
    >
      <Text style={disabled ? styles.off : danger ? styles.danger : styles.label}>{title}</Text>
      {note ? <Text style={styles.note}>{note}</Text> : null}
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  outside: { flex: 1, backgroundColor: SCRIM },
  card: {
    paddingHorizontal: space.lg,
    paddingTop: space.lg,
    paddingBottom: space.md,
    borderTopLeftRadius: 28,
    borderTopRightRadius: 28,
    backgroundColor: colors.background,
  },
  title: { fontSize: 20, fontWeight: "600", color: colors.text, marginBottom: space.sm },
  action: {
    minHeight: 54,
    justifyContent: "center",
    gap: 2,
    paddingVertical: 10,
    borderTopWidth: 1,
    borderTopColor: colors.border,
  },
  pressed: { opacity: 0.6 },
  label: { fontSize: 17, fontWeight: "600", color: colors.text },
  danger: { fontSize: 17, fontWeight: "600", color: colors.danger },
  off: { fontSize: 17, fontWeight: "600", color: colors.muted },
  note: { fontSize: 14, color: colors.muted },
}));
