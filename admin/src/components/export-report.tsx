"use client";

import { useEffect, useRef, useState } from "react";

import { ErrorText } from "@/components/error-text";
import { api, ApiError } from "@/lib/client/api";
import type { ExportFormat, ExportScope, ReportExport } from "@/lib/client/types";
import { useWorkspace } from "@/lib/client/workspace";

export const EXPORT_POLL_MS = 2_000;
/** How long the page keeps asking before it offers "Check again". */
export const EXPORT_WAIT_MS = 120_000;

const FAILURES: Record<string, string> = {
  access_lost: "You can no longer read this report, so there is no file.",
  export_too_large: "The file would be too large. Try a shorter period.",
  report_timeout: "The report took too long. Try a shorter period.",
  storage_unavailable: "The file couldn't be saved. Try again later.",
  build_failed: "The file couldn't be built. Try again.",
  build_timed_out: "Building the file took too long. Try again.",
};

type Phase =
  | { name: "idle" }
  | { name: "requesting" }
  | { name: "refused"; error: unknown }
  // ``round`` counts "Check again": each one reads at once and waits afresh.
  | { name: "waiting"; id: string; round: number }
  | { name: "stopped"; id: string; round: number; error: unknown }
  | { name: "ready"; id: string; format: ExportFormat; error: unknown }
  | { name: "over"; message: string };

/** Where an answer about the export leaves the page, or null while it is being built. */
function settled(found: ReportExport): Phase | null {
  if (found.status === "ready") return { name: "ready", id: found.id, format: found.format, error: null };
  if (found.status === "expired") return { name: "over", message: "That file is no longer available." };
  if (found.status !== "failed") return null;
  return { name: "over", message: FAILURES[found.error_code ?? ""] ?? "The export failed. Try again." };
}

/** Send the browser to the attachment; the page stays open. Only web links are followed. */
function follow(url: string | null): void {
  const target = url === null ? null : new URL(url);
  if (target === null || (target.protocol !== "https:" && target.protocol !== "http:")) {
    throw new Error("export_link_refused");
  }
  const link = document.createElement("a");
  link.href = target.href;
  link.rel = "noreferrer";
  link.click();
}

/**
 * "Export CSV" and "Export PDF" for the report on screen, then the wait and the
 * download. Mount it only with a shown report: it is dropped with the report, so
 * a file for one period or oversight choice is never offered under another.
 */
export function ExportReport({
  scope,
  from,
  to,
  groupId,
  oversight = false,
}: {
  scope: ExportScope;
  from: string;
  to: string;
  groupId?: string;
  oversight?: boolean;
}) {
  const { workspace } = useWorkspace();
  const base = `/workspaces/${workspace.id}/exports`;
  const [phase, setPhase] = useState<Phase>({ name: "idle" });
  const [downloading, setDownloading] = useState(false);
  // Set at once, unlike state, so a double click sends one request.
  const inFlight = useRef(false);
  const shown = useRef(false);

  useEffect(() => {
    shown.current = true;
    return () => {
      shown.current = false;
    };
  }, []);

  const waitingId = phase.name === "waiting" ? phase.id : null;
  const round = phase.name === "waiting" ? phase.round : 0;

  useEffect(() => {
    if (waitingId === null) return;
    let cancelled = false;
    let next: ReturnType<typeof setTimeout>;

    async function read() {
      try {
        const answer = settled(await api<ReportExport>(`${base}/${waitingId}`));
        if (cancelled) return;
        if (answer === null) next = setTimeout(() => void read(), EXPORT_POLL_MS);
        else setPhase(answer);
      } catch (error) {
        if (!cancelled) setPhase({ name: "stopped", id: waitingId!, round, error });
      }
    }

    next = setTimeout(() => void read(), round === 0 ? EXPORT_POLL_MS : 0);
    const giveUp = setTimeout(() => setPhase({ name: "stopped", id: waitingId, round, error: null }), EXPORT_WAIT_MS);
    return () => {
      cancelled = true;
      clearTimeout(next);
      clearTimeout(giveUp);
    };
  }, [base, waitingId, round]);

  async function request(format: ExportFormat) {
    if (inFlight.current) return;
    inFlight.current = true;
    setPhase({ name: "requesting" });
    const filters = { from, to, ...(groupId && { group_id: groupId }), ...(oversight && { oversight: true }) };
    try {
      const { export_id } = await api<{ export_id: string }>(base, {
        method: "POST",
        body: { scope, format, filters },
      });
      setPhase({ name: "waiting", id: export_id, round: 0 });
    } catch (error) {
      setPhase({ name: "refused", error });
    } finally {
      inFlight.current = false;
    }
  }

  async function download(ready: Extract<Phase, { name: "ready" }>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setDownloading(true);
    setPhase({ ...ready, error: null });
    try {
      // A fresh read each time: the link lasts only a few minutes.
      const found = await api<ReportExport>(`${base}/${ready.id}`);
      // The report this file belongs to may be gone by now.
      if (!shown.current) return;
      const answer = settled(found);
      if (answer?.name === "over") setPhase(answer);
      else follow(found.download_url);
    } catch (error) {
      setPhase({ ...ready, error });
    } finally {
      inFlight.current = false;
      setDownloading(false);
    }
  }

  // An export given up on may still be running, so no second one is asked for.
  const busy = phase.name === "requesting" || phase.name === "waiting" || phase.name === "stopped";

  return (
    <section className="stack card" aria-label="Export">
      <div className="row">
        <button type="button" className="secondary" onClick={() => void request("csv")} disabled={busy || downloading}>
          Export CSV
        </button>
        <button type="button" className="secondary" onClick={() => void request("pdf")} disabled={busy || downloading}>
          Export PDF
        </button>
      </div>
      <p className="muted">PDFs print Urdu and other non-Latin text as &quot;?&quot;. Use CSV for names in Urdu.</p>
      <p role="status">
        {phase.name === "waiting" && "Preparing your file…"}
        {phase.name === "stopped" && phase.error === null && "Your file isn't ready yet."}
        {phase.name === "ready" && `Your ${phase.format.toUpperCase()} file is ready.`}
      </p>
      {phase.name === "waiting" && <p className="muted">Stay on this page until it is ready.</p>}
      {phase.name === "refused" && <Refusal error={phase.error} />}
      {phase.name === "stopped" && (
        <>
          {phase.error !== null && <ErrorText error={phase.error} />}
          <div className="row">
            <button type="button" onClick={() => setPhase({ name: "waiting", id: phase.id, round: phase.round + 1 })}>
              Check again
            </button>
          </div>
        </>
      )}
      {phase.name === "ready" && (
        <>
          {phase.error !== null && <ErrorText error={phase.error} />}
          <div className="row">
            <button type="button" onClick={() => void download(phase)} disabled={downloading}>
              Download
            </button>
          </div>
        </>
      )}
      {phase.name === "over" && (
        <p role="alert" className="fail">
          {phase.message}
        </p>
      )}
    </section>
  );
}

/** Why the export was not accepted. Its rate limit is hourly, unlike the usual one. */
function Refusal({ error }: { error: unknown }) {
  if (!(error instanceof ApiError) || error.code !== "rate_limited") return <ErrorText error={error} />;
  return (
    <p role="alert" className="fail">
      You&apos;ve reached the hourly export limit. Try again later.
    </p>
  );
}
