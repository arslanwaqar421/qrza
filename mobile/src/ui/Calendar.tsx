import { useState } from "react";
import { Pressable, Text, View } from "react-native";

import { monthGrid, monthTitle, shiftMonth } from "../data/calendar";
import { formatDay } from "../data/dates";
import { Icon } from "./Icon";
import { makeStyles, useColors } from "./theme";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

type Props = {
  /** The day picked, YYYY-MM-DD; "" for none yet. */
  value: string;
  today: string;
  /** The first and last day that can be picked. */
  min: string;
  max: string;
  disabled?: boolean;
  onPick: (day: string) => void;
};

/** A month at a time; a tap picks the day. */
export function Calendar({ value, today, min, max, disabled = false, onPick }: Props) {
  const styles = useStyles();
  const [month, setMonth] = useState(() => (value || today).slice(0, 7));
  return (
    <View>
      <View style={styles.head}>
        <Step
          label="Previous month"
          icon="back"
          off={month <= min.slice(0, 7)}
          onPress={() => setMonth(shiftMonth(month, -1))}
        />
        <Text style={styles.month} accessibilityLiveRegion="polite">
          {monthTitle(month)}
        </Text>
        <Step
          label="Next month"
          icon="forward"
          off={month >= max.slice(0, 7)}
          onPress={() => setMonth(shiftMonth(month, 1))}
        />
      </View>
      <View
        style={styles.week}
        accessibilityElementsHidden
        importantForAccessibility="no-hide-descendants"
        aria-hidden
      >
        {WEEKDAYS.map((name) => (
          <Text key={name} style={styles.weekday} maxFontSizeMultiplier={1.3}>
            {name}
          </Text>
        ))}
      </View>
      {monthGrid(month).map((week, index) => (
        <View key={index} style={styles.week}>
          {week.map((day, at) => {
            if (!day) return <View key={at} style={styles.day} />;
            const picked = day === value;
            const off = disabled || day < min || day > max;
            return (
              <Pressable
                key={day}
                accessibilityRole="button"
                accessibilityLabel={formatDay(day)}
                accessibilityState={{ selected: picked, disabled: off }}
                disabled={off}
                onPress={() => onPick(day)}
                style={[
                  styles.day,
                  day === today ? styles.today : null,
                  picked ? styles.picked : null,
                ]}
              >
                <Text
                  style={picked ? styles.pickedText : off ? styles.offText : styles.dayText}
                  maxFontSizeMultiplier={1.3}
                >
                  {Number(day.slice(8))}
                </Text>
              </Pressable>
            );
          })}
        </View>
      ))}
    </View>
  );
}

function Step({
  label,
  icon,
  off,
  onPress,
}: {
  label: string;
  icon: "back" | "forward";
  off: boolean;
  onPress: () => void;
}) {
  const styles = useStyles();
  const colors = useColors();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: off }}
      disabled={off}
      onPress={onPress}
      style={styles.step}
    >
      <Icon name={icon} color={off ? colors.border : colors.primary} size={22} weight={2.2} />
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  head: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  step: { width: 44, height: 44, alignItems: "center", justifyContent: "center" },
  month: { fontSize: 17, fontWeight: "600", color: colors.text },
  week: { flexDirection: "row" },
  weekday: { flex: 1, textAlign: "center", fontSize: 13, color: colors.muted, paddingBottom: 4 },
  day: {
    flex: 1,
    height: 44,
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 15,
    borderWidth: 1,
    borderColor: "transparent",
  },
  today: { borderColor: colors.border },
  picked: { backgroundColor: colors.button },
  dayText: { fontSize: 16, fontWeight: "500", color: colors.text },
  offText: { fontSize: 16, color: colors.muted, opacity: 0.5 },
  pickedText: { fontSize: 16, fontWeight: "700", color: colors.onButton },
}));
