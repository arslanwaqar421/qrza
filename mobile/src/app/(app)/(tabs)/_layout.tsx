import { useRouter } from "expo-router";
import { Tabs } from "expo-router/js-tabs";

import { TabBar, type TabName } from "../../../ui/TabBar";

export default function TabsLayout() {
  const router = useRouter();
  return (
    <Tabs
      screenOptions={{ headerShown: false }}
      tabBar={({ state }) => (
        <TabBar
          active={state.routes[state.index].name as TabName}
          onOpen={(href) => router.navigate(href)}
          onAdd={() => router.push("/add")}
        />
      )}
    >
      <Tabs.Screen name="index" />
      <Tabs.Screen name="groups" />
      <Tabs.Screen name="activity" />
      <Tabs.Screen name="account" />
    </Tabs>
  );
}
