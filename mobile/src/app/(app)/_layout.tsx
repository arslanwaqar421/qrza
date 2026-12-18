import { Stack } from "expo-router";

import { usePushResponses } from "../../notifications/usePushResponses";

export const unstable_settings = { anchor: "index" };

export default function AppLayout() {
  usePushResponses();
  return <Stack screenOptions={{ headerBackButtonDisplayMode: "minimal" }} />;
}
