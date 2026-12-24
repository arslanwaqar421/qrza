/**
 * The exported file on the phone: download it from the link storage gave,
 * hand it to the system share sheet, and empty the folder it lives in.
 *
 * Nothing here logs, and no error carries the link, the path or the contents.
 */

import { Directory, File, Paths } from "expo-file-system";
import * as Sharing from "expo-sharing";

import type { ExportFormat } from "../api/exports";
import { session } from "../auth/session";

const FORMATS: Record<ExportFormat, { mime: string; uti: string }> = {
  csv: { mime: "text/csv", uti: "public.comma-separated-values-text" },
  pdf: { mime: "application/pdf", uti: "com.adobe.pdf" },
};

/** The folder for exported files, in the app's cache. */
const folder = () => new Directory(Paths.cache, "exports");

/** `qrza-report-{scope}-{from}-{to}.{csv|pdf}`, as the API names its download. */
export function exportFileName(
  scope: string,
  from: string,
  to: string,
  format: ExportFormat,
): string {
  return `qrza-report-${scope}-${from}-${to}.${format}`;
}

/** Remove every exported file. A folder that isn't there is already empty. */
export function clearExports(): void {
  const directory = folder();
  if (directory.exists) directory.delete();
}

/**
 * Download to the folder, emptied first. The link points at storage and is
 * signed, so the request carries no bearer token and no QRZA header. Returns
 * the file's location, for sharing.
 */
export async function downloadExport(url: string, name: string): Promise<string> {
  clearExports();
  const directory = folder();
  directory.create({ intermediates: true, idempotent: true });
  const file = await File.downloadFileAsync(url, new File(directory, name), {
    idempotent: true,
  });
  return file.uri;
}

export type ShareResult = "shared" | "unavailable";

/**
 * Open the share sheet for a downloaded file. Closing the sheet is not an
 * error. The file stays: the receiving app may still be reading it.
 */
export async function shareExport(uri: string, format: ExportFormat): Promise<ShareResult> {
  if (!(await Sharing.isAvailableAsync())) return "unavailable";
  const { mime, uti } = FORMATS[format];
  await Sharing.shareAsync(uri, { mimeType: mime, UTI: uti, dialogTitle: "Share report" });
  return "shared";
}

/**
 * Empty the folder when the person signs out, so the next one on this phone
 * finds none of their reports. Best effort: signing out never waits on it.
 * Returns the undo, for tests.
 */
export function startExportCleanup(): () => void {
  const quietly = () => {
    try {
      clearExports();
    } catch {
      // Ignored: signing out goes on.
    }
  };
  const stopSignOut = session.onSignOut(() => {
    quietly();
  });
  // A session that ends without a sign-out (an expired refresh token), or a
  // launch with nobody signed in, leaves the folder to be emptied here.
  const stopState = session.subscribe(() => {
    if (session.getState().status === "signedOut") quietly();
  });
  if (session.getState().status === "signedOut") quietly();
  return () => {
    stopSignOut();
    stopState();
  };
}
