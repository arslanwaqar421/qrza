/**
 * Report exports (API spec 11.3): ask for a CSV or PDF of the personal or a
 * group report, then read where it is. A ready export carries a download link
 * to storage that lasts 5 minutes; it must be fetched without QRZA headers.
 */

import { session } from "../auth/session";
import { segment } from "./http";

export type ExportFormat = "csv" | "pdf";
export type ExportScope = "personal" | "group";

export type ExportStatus = "queued" | "running" | "ready" | "failed" | "expired";

export type ExportRequest = {
  scope: ExportScope;
  format: ExportFormat;
  /** Required for, and only sent with, a group export. */
  groupId?: string;
  from: string;
  to: string;
};

export type ExportState = {
  id: string;
  scope: string;
  format: string;
  status: ExportStatus;
  created_at: string;
  finished_at: string | null;
  error_code: string | null;
  /** Only while `ready`; valid for 5 minutes. Never log or show it. */
  download_url: string | null;
  download_expires_at: string | null;
};

const exportsPath = (workspaceId: string) => `/workspaces/${segment(workspaceId)}/exports`;

/**
 * The body for a request. A personal export sends no group, a group export
 * always does, and `oversight` is never sent.
 */
export function exportBody({ scope, format, groupId, from, to }: ExportRequest) {
  if (scope === "group" && !groupId) throw new Error("a group export needs a group");
  return {
    scope,
    format,
    filters: { ...(scope === "group" ? { group_id: groupId } : {}), from, to },
  };
}

/** Queue an export; the answer is its id. */
export async function requestExport(
  workspaceId: string,
  request: ExportRequest,
  signal?: AbortSignal,
): Promise<{ export_id: string }> {
  return session.authorized<{ export_id: string }>(exportsPath(workspaceId), {
    method: "POST",
    body: exportBody(request),
    signal,
  });
}

export function getExport(
  workspaceId: string,
  exportId: string,
  signal?: AbortSignal,
): Promise<ExportState> {
  return session.authorized<ExportState>(`${exportsPath(workspaceId)}/${segment(exportId)}`, {
    signal,
  });
}
