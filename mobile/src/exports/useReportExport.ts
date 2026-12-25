/**
 * Export the report on screen: ask for a file, read its status every 2
 * seconds, download it when ready and open the share sheet.
 *
 * - One export at a time; a second tap while one is under way does nothing.
 * - Reading stops while the screen is not in view or the app is in the
 *   background, and carries on with the same export on return. The share
 *   sheet only opens over this screen.
 * - After 2 minutes reading stops; "check again" reads the same export.
 * - Nothing here logs: links, paths and contents stay out of errors.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { AppState } from "react-native";

import {
  type ExportFormat,
  type ExportScope,
  type ExportState,
  getExport,
  requestExport,
} from "../api/exports";
import { AbortedError, SignedOutError } from "../api/errors";
import { useScreenFocus } from "../data/useScreenFocus";
import { downloadExport, exportFileName, shareExport } from "./exportFile";
import {
  DOWNLOAD_FAILED_TEXT,
  EXPIRED_TEXT,
  failureText,
  requestText,
  SHARE_FAILED_TEXT,
  SHARING_UNAVAILABLE_TEXT,
} from "./exportText";

/** Read every 2 seconds, for at most 2 minutes. */
export const POLL_INTERVAL_MS = 2_000;
export const POLL_LIMIT_MS = 120_000;

export type ExportPhase =
  | { kind: "idle" }
  | { kind: "requesting"; format: ExportFormat }
  /** Waiting for the file; `startedAt` is when this wait began. */
  | { kind: "preparing"; format: ExportFormat; id: string; startedAt: number }
  /** Reading stopped (2 minutes, or a read failed); the same export can be read again. */
  | { kind: "stalled"; format: ExportFormat; id: string; problem: string | null }
  | { kind: "downloading"; format: ExportFormat; id: string }
  | { kind: "download_failed"; format: ExportFormat; id: string }
  /** On the phone; `shared` once the share sheet has been opened. */
  | { kind: "ready"; format: ExportFormat; uri: string; shared: boolean }
  /** The server gave up on it, or it is gone. */
  | { kind: "failed"; message: string };

export type ReportExportTarget = {
  workspaceId: string;
  scope: ExportScope;
  groupId?: string;
  /** The days of the report on screen. */
  from: string;
  to: string;
};

export type ReportExport = {
  phase: ExportPhase;
  /** Why the last ask was refused, or why sharing didn't open. */
  notice: string | null;
  /** True while a new export must not be asked for. */
  busy: boolean;
  start: (format: ExportFormat) => void;
  checkAgain: () => void;
  retryDownload: () => void;
  shareAgain: () => void;
};

const BUSY: ExportPhase["kind"][] = [
  "requesting",
  "preparing",
  "stalled",
  "downloading",
  "download_failed",
];

export function useReportExport(target: ReportExportTarget): ReportExport {
  const [phase, setPhase] = useState<ExportPhase>({ kind: "idle" });
  const [notice, setNotice] = useState<string | null>(null);
  const [focused, setFocused] = useState(true);
  const [foreground, setForeground] = useState(AppState.currentState !== "background");
  const lock = useRef(false);
  const mounted = useRef(true);
  const watching = focused && foreground;
  const watchingRef = useRef(watching);
  const latest = useRef(target);
  // Kept current for callbacks that outlive a render; written after it commits.
  useEffect(() => {
    watchingRef.current = watching;
    latest.current = target;
  });

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      watchingRef.current = false;
    };
  }, []);
  useScreenFocus(
    useCallback(() => {
      setFocused(true);
      return () => setFocused(false);
    }, []),
  );
  useEffect(() => {
    const listener = AppState.addEventListener("change", (next) => {
      setForeground(next !== "background");
    });
    return () => listener.remove();
  }, []);

  const settle = useCallback((next: ExportPhase) => {
    if (!mounted.current) return;
    setPhase(next);
    if (!BUSY.includes(next.kind)) lock.current = false;
  }, []);

  const share = useCallback(
    async (format: ExportFormat, uri: string) => {
      if (!mounted.current) return;
      // Never open the sheet over another screen: the file waits for a tap.
      if (!watchingRef.current) {
        settle({ kind: "ready", format, uri, shared: false });
        return;
      }
      let message: string | null = null;
      try {
        if ((await shareExport(uri, format)) === "unavailable") {
          message = SHARING_UNAVAILABLE_TEXT;
        }
      } catch {
        message = SHARE_FAILED_TEXT;
      }
      if (!mounted.current) return;
      setNotice(message);
      settle({ kind: "ready", format, uri, shared: message === null });
    },
    [settle],
  );

  const download = useCallback(
    async (state: ExportState, format: ExportFormat) => {
      const { scope, from, to } = latest.current;
      if (!state.download_url) {
        settle({ kind: "stalled", format, id: state.id, problem: DOWNLOAD_FAILED_TEXT });
        return;
      }
      settle({ kind: "downloading", format, id: state.id });
      let uri: string;
      try {
        uri = await downloadExport(state.download_url, exportFileName(scope, from, to, format));
      } catch {
        settle({ kind: "download_failed", format, id: state.id });
        return;
      }
      await share(format, uri);
    },
    [settle, share],
  );

  const start = useCallback(
    (format: ExportFormat) => {
      if (lock.current) return;
      lock.current = true;
      setNotice(null);
      setPhase({ kind: "requesting", format });
      const { workspaceId, scope, groupId, from, to } = latest.current;
      requestExport(workspaceId, { scope, format, groupId, from, to })
        .then((created) => {
          settle({ kind: "preparing", format, id: created.export_id, startedAt: Date.now() });
        })
        .catch((error: unknown) => {
          if (!(error instanceof SignedOutError)) setNotice(requestText(error));
          settle({ kind: "idle" });
        });
    },
    [settle],
  );

  // Read the status while the screen is in view, every 2 seconds.
  useEffect(() => {
    if (phase.kind !== "preparing" || !watching) return;
    const { format, id, startedAt } = phase;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    const read = async () => {
      if (Date.now() - startedAt >= POLL_LIMIT_MS) {
        settle({ kind: "stalled", format, id, problem: null });
        return;
      }
      let state: ExportState;
      try {
        state = await getExport(latest.current.workspaceId, id, controller.signal);
      } catch (error) {
        if (controller.signal.aborted || error instanceof AbortedError) return;
        if (error instanceof SignedOutError) return;
        settle({ kind: "stalled", format, id, problem: requestText(error) });
        return;
      }
      if (controller.signal.aborted) return;
      if (state.status === "ready") {
        await download(state, format);
      } else if (state.status === "failed") {
        settle({ kind: "failed", message: failureText(state.error_code) });
      } else if (state.status === "expired") {
        settle({ kind: "failed", message: EXPIRED_TEXT });
      } else {
        timer = setTimeout(() => void read(), POLL_INTERVAL_MS);
      }
    };
    void read();
    return () => {
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [phase, watching, download, settle]);

  // Reads the same export again, from now: used after 2 minutes and after a failed download.
  const again = useCallback(() => {
    setNotice(null);
    setPhase((current) =>
      current.kind === "stalled" || current.kind === "download_failed"
        ? { kind: "preparing", format: current.format, id: current.id, startedAt: Date.now() }
        : current,
    );
  }, []);

  const shareAgain = useCallback(() => {
    if (phase.kind !== "ready") return;
    setNotice(null);
    void share(phase.format, phase.uri);
  }, [phase, share]);

  return {
    phase,
    notice,
    busy: BUSY.includes(phase.kind),
    start,
    checkAgain: again,
    retryDownload: again,
    shareAgain,
  };
}
