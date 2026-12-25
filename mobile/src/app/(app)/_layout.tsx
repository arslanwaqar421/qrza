import { Stack } from "expo-router";

import { usePushResponses } from "../../notifications/usePushResponses";
import { headerStyle, useColors } from "../../ui/theme";

export const unstable_settings = { anchor: "(tabs)" };

export default function AppLayout() {
  usePushResponses();
  return (
    <Stack screenOptions={headerStyle(useColors())}>
      <Stack.Screen name="(tabs)" options={{ headerShown: false }} />
      <Stack.Screen name="add" options={{ title: "Add expense" }} />
    </Stack>
  );
}
