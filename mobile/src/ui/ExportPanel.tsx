import { useEffect } from "react";
import { AccessibilityInfo, Text, View } from "react-native";

import { PREPARING_TEXT, STALLED_TEXT } from "../exports/exportText";
import { type ReportExportTarget, useReportExport } from "../exports/useReportExport";
import { Button } from "./Button";
import { Notice } from "./Notice";
import { makeStyles, space } from "./theme";

/**
 * Export the report shown: a CSV or a PDF, shared from the phone. Put it under
 * a key for the report's period, so a new period starts without the old file.
 */
export function ExportPanel(target: ReportExportTarget) {
  const styles = useStyles();
  const { phase, notice, busy, start, checkAgain, retryDownload, shareAgain } =
    useReportExport(target);

  const preparing = phase.kind === "preparing";
  useEffect(() => {
    if (preparing) AccessibilityInfo.announceForAccessibility(PREPARING_TEXT);
  }, [preparing]);

  return (
    <View style={styles.box}>
      <Text style={styles.heading} accessibilityRole="header">
        Export
      </Text>
      <View style={styles.buttons}>
        <Button
          title="Export CSV"
          variant="secondary"
          disabled={busy}
          onPress={() => start("csv")}
        />
        <Button title="Export PDF" variant="secondary" disabled={busy} onPress={() => start("pdf")} />
      </View>
      <Text style={styles.muted}>
        PDFs show names in Urdu and other non-Latin scripts as &quot;?&quot;. Use CSV for those.
      </Text>
      <Notice message={notice} />
      {phase.kind === "requesting" || phase.kind === "preparing" || phase.kind === "downloading" ? (
        <Text style={styles.status} accessibilityLiveRegion="polite">
          {phase.kind === "downloading" ? "Downloading your file…" : PREPARING_TEXT}
        </Text>
      ) : null}
      {phase.kind === "stalled" ? (
        <View style={styles.box}>
          <Text style={styles.status} accessibilityRole="alert">
            {phase.problem ?? STALLED_TEXT}
          </Text>
          <Button title="Check again" variant="secondary" onPress={checkAgain} />
        </View>
      ) : null}
      {phase.kind === "download_failed" ? (
        <View style={styles.box}>
          <Text style={styles.status} accessibilityRole="alert">
            The file couldn&apos;t be downloaded.
          </Text>
          <Button title="Try again" variant="secondary" onPress={retryDownload} />
        </View>
      ) : null}
      {phase.kind === "failed" ? (
        <Text style={styles.status} accessibilityRole="alert">
          {phase.message}
        </Text>
      ) : null}
      {phase.kind === "ready" ? (
        <Button
          title={phase.shared ? "Share again" : "Share file"}
          variant="secondary"
          onPress={shareAgain}
        />
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  box: { gap: space.xs },
  buttons: { gap: space.xs },
  heading: { fontSize: 18, fontWeight: "600", color: colors.text },
  muted: { fontSize: 13, color: colors.muted },
  status: { fontSize: 15, color: colors.text },
}));
