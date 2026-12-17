import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import { StyleSheet, Text, View } from "react-native";

import { API_URL } from "./src/config";

type Status = "checking" | "ok" | "unreachable";

export default function App() {
  const [status, setStatus] = useState<Status>("checking");

  useEffect(() => {
    const controller = new AbortController();
    fetch(`${API_URL}/health`, { signal: controller.signal })
      .then((response) => setStatus(response.ok ? "ok" : "unreachable"))
      .catch(() => {
        if (!controller.signal.aborted) setStatus("unreachable");
      });
    return () => controller.abort();
  }, []);

  const label = {
    checking: "Checking the API…",
    ok: "API is up",
    unreachable: `Can't reach the API at ${API_URL}`,
  }[status];

  return (
    <View style={styles.container}>
      <Text style={styles.title}>QRZA</Text>
      <Text style={styles.subtitle}>Split bills, track who owes whom, settle up.</Text>
      <Text style={status === "ok" ? styles.ok : styles.muted}>{label}</Text>
      <StatusBar style="auto" />
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    gap: 12,
    padding: 24,
    backgroundColor: "#fff",
  },
  title: { fontSize: 32, fontWeight: "700" },
  subtitle: { fontSize: 16, color: "#374151", textAlign: "center" },
  muted: { fontSize: 14, color: "#6b7280", textAlign: "center" },
  ok: { fontSize: 14, color: "#15803d" },
});
