/** Words for what can go wrong with an export. Server wording is never shown. */

import { ApiError, messageFor } from "../api/errors";

const FAILURES: Record<string, string> = {
  access_lost: "You can no longer open this report, so the file isn't available.",
  export_too_large: "This report is too big to export. Choose a shorter period and try again.",
  report_timeout: "The report took too long to build. Choose a shorter period and try again.",
  storage_unavailable: "The file couldn't be stored just now. Try exporting again.",
  build_failed: "The file couldn't be built. Try exporting again.",
  build_timed_out: "The file took too long to build. Try exporting again.",
};

/** Why an export the server gave up on failed, by its `error_code`. */
export function failureText(code: string | null): string {
  return (code ? FAILURES[code] : undefined) ?? "The export failed. Try exporting again.";
}

export const EXPIRED_TEXT = "This file is no longer available. Export it again.";
export const DOWNLOAD_FAILED_TEXT = "The file couldn't be downloaded. Try again.";
export const SHARE_FAILED_TEXT = "The share sheet couldn't be opened. Try again.";
export const SHARING_UNAVAILABLE_TEXT = "Sharing isn't available on this device.";
export const PREPARING_TEXT = "Preparing your file…";
export const STALLED_TEXT = "This is taking longer than usual.";

/** Why asking for an export (or reading it) was refused. */
export function requestText(error: unknown): string {
  if (error instanceof ApiError && error.status === 429) {
    if (error.code === "too_many_exports") {
      return "You already have exports in progress. Wait for them to finish, then try again.";
    }
    if (error.code === "rate_limited") {
      return "You've reached the hourly export limit. Try again later.";
    }
  }
  return messageFor(error);
}
