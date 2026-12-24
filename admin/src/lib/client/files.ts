import { api, ApiError, CSRF_HEADERS, notifySignedOut, toError } from "./api";
import type { Attachment } from "./types";

/** The API's limits (API spec 8.4); it still makes the final decision. */
export const MAX_FILE_BYTES = 10 * 1024 * 1024;
export const ACCEPTED_TYPES = ["image/jpeg", "image/png", "image/webp"] as const;
export const ACCEPT_ATTRIBUTE = ACCEPTED_TYPES.join(",");

export type FilePurpose = "expense_receipt" | "settlement_proof";


/**
 * Throws the error the API would give for a wrong type (415) or size (413), so
 * nothing is uploaded for a file that would be refused. The admin server then
 * checks the real bytes, not just the declared type.
 */
export function checkFile(file: Pick<File, "type" | "size">): void {
  if (!(ACCEPTED_TYPES as readonly string[]).includes(file.type)) throw new ApiError(415, "file_type_not_allowed");
  if (file.size > MAX_FILE_BYTES) throw new ApiError(413, "file_too_large");
  if (file.size === 0) throw new ApiError(422, "validation_failed");
}

/** Where the browser loads a file from: through the admin server, never a storage URL. */
export function fileUrl(workspaceId: string, fileId: string, oversight: boolean): string {
  return `/api/files/${workspaceId}/${fileId}${oversight ? "?oversight=true" : ""}`;
}

/** "340 KB" / "2.1 MB". */
export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** Send a file through the admin server to storage; resolves with the new file's id. */
export async function uploadFile(workspaceId: string, purpose: FilePurpose, file: File): Promise<string> {
  checkFile(file);
  const form = new FormData();
  form.append("workspace_id", workspaceId);
  form.append("purpose", purpose);
  form.append("file", file);
  const response = await fetch("/api/files/upload", {
    method: "POST",
    headers: { Accept: "application/json", ...CSRF_HEADERS },
    body: form,
    credentials: "same-origin",
    cache: "no-store",
  });
  if (response.status === 401) {
    notifySignedOut();
    throw await toError(response);
  }
  if (!response.ok) throw await toError(response);
  const body = (await response.json()) as { file_id?: unknown };
  if (typeof body.file_id !== "string") throw new ApiError(502, "bad_upstream_response");
  return body.file_id;
}

/** Waits before each retry: about 1, 2, 4, 8 and 15 seconds, 30 in all. */
export const RETRY_DELAYS_MS = [1000, 2000, 4000, 8000, 15000];

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * Attach an uploaded file to a parent record. The worker checks a new file in
 * the background, so the API answers 409 file_not_ready until it is done; this
 * retries with backoff, then gives up with that same error.
 */
export async function attachFile<T = Attachment>(
  attachPath: string,
  fileId: string,
  options: { delays?: readonly number[]; sleep?: (ms: number) => Promise<void> } = {},
): Promise<T> {
  const { delays = RETRY_DELAYS_MS, sleep = wait } = options;
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await api<T>(attachPath, { method: "POST", body: { file_id: fileId } });
    } catch (error) {
      const notReady = error instanceof ApiError && error.status === 409 && error.code === "file_not_ready";
      if (!notReady || attempt >= delays.length) throw error;
      await sleep(delays[attempt]);
    }
  }
}

/** Upload a file and attach it to a record (``attachPath`` is e.g. "/workspaces/{id}/expenses/{id}/attachments"). */
export async function uploadAndAttach<T = Attachment>(
  workspaceId: string,
  purpose: FilePurpose,
  attachPath: string,
  file: File,
  options?: Parameters<typeof attachFile>[2],
): Promise<T> {
  const fileId = await uploadFile(workspaceId, purpose, file);
  return attachFile<T>(attachPath, fileId, options);
}
