/**
 * Receipts, payment proofs (API spec 8.4) and pictures (profile pictures,
 * workspace logos, group images): the upload request, the
 * presigned POST straight to storage, completion, attaching, download links
 * and detaching. Nothing here logs, and no error carries a presigned URL, a
 * form field or a local path.
 */

import { fetch } from "expo/fetch";
import { File } from "expo-file-system";

import { session } from "../auth/session";
import { AbortedError, ApiError, NetworkError } from "./errors";
import { segment } from "./http";

/** The backend's `MAX_FILE_BYTES` and accepted types. */
export const MAX_FILE_BYTES = 10 * 1024 * 1024;
export const IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"] as const;

export const STORAGE_TIMEOUT_MS = 60_000;
/** Waits between attach attempts while the worker checks the file. */
export const ATTACH_RETRY_MS = [1_000, 2_000, 4_000, 8_000, 15_000] as const;

export type Attachment = {
  file_id: string;
  content_type: string;
  size_bytes: number;
  attached_by: string;
  attached_at: string;
};

export type UploadPurpose =
  | "expense_receipt"
  | "settlement_proof"
  | "avatar"
  | "workspace_logo"
  | "group_image";
/** What a file is attached to. */
export type AttachTarget = { kind: "expenses" | "settlements"; id: string };
/** What a picture shows: the signed-in person, a workspace, or a group in it. */
export type PictureTarget =
  | { kind: "avatar" }
  | { kind: "logo"; workspaceId: string }
  | { kind: "group"; workspaceId: string; groupId: string };
/** An image on this device, already checked against the types and size above. */
export type LocalImage = { uri: string; type: string; size: number };

export type Upload = {
  file_id: string;
  url: string;
  fields: Record<string, string>;
  expires_at: string;
};

export type UploadStage = "uploading" | "checking";

export type UploadOutcome =
  | { status: "attached"; fileId: string }
  /** The worker's check did not accept the file. */
  | { status: "refused" }
  /**
   * The bytes are in storage but the file isn't attached yet: still being
   * checked (`error` null), or a call failed. `resumeAttach` carries on.
   */
  | { status: "waiting"; fileId: string; error: unknown };

const workspacePath = (workspaceId: string) => `/workspaces/${segment(workspaceId)}`;
const attachmentsPath = (workspaceId: string, target: AttachTarget) =>
  `${workspacePath(workspaceId)}/${target.kind}/${segment(target.id)}/attachments`;

export function requestUpload(
  workspaceId: string,
  body: { purpose: UploadPurpose; content_type: string; size_bytes: number },
  signal?: AbortSignal,
): Promise<Upload> {
  return session.authorized<Upload>(`${workspacePath(workspaceId)}/uploads`, {
    method: "POST",
    body,
    signal,
  });
}

export async function completeUpload(
  workspaceId: string,
  fileId: string,
  signal?: AbortSignal,
): Promise<void> {
  await session.authorized(`${workspacePath(workspaceId)}/uploads/${segment(fileId)}/complete`, {
    method: "POST",
    signal,
  });
}

/** A download link that lasts 5 minutes, so ask each time it is needed. */
export function getFileUrl(
  workspaceId: string,
  fileId: string,
  signal?: AbortSignal,
): Promise<{ url: string; expires_at: string }> {
  return session.authorized(`${workspacePath(workspaceId)}/files/${segment(fileId)}/url`, {
    signal,
  });
}

function picturePath(target: PictureTarget): string {
  if (target.kind === "avatar") return "/me/avatar";
  const workspace = workspacePath(target.workspaceId);
  if (target.kind === "logo") return `${workspace}/logo`;
  return `${workspace}/groups/${segment(target.groupId)}/image`;
}

const isPicture = (target: AttachTarget | PictureTarget): target is PictureTarget =>
  target.kind === "avatar" || target.kind === "logo" || target.kind === "group";

export function attachFile(
  workspaceId: string,
  target: AttachTarget | PictureTarget,
  fileId: string,
  signal?: AbortSignal,
): Promise<unknown> {
  if (isPicture(target)) {
    return session.authorized(picturePath(target), {
      method: "PUT",
      body: { file_id: fileId },
      signal,
    });
  }
  return session.authorized<Attachment>(attachmentsPath(workspaceId, target), {
    method: "POST",
    body: { file_id: fileId },
    signal,
  });
}

/** Only expense receipts can be detached; payment proofs stay. */
export async function detachReceipt(
  workspaceId: string,
  expenseId: string,
  fileId: string,
  signal?: AbortSignal,
): Promise<void> {
  const path = attachmentsPath(workspaceId, { kind: "expenses", id: expenseId });
  await session.authorized(`${path}/${segment(fileId)}`, { method: "DELETE", signal });
}

/**
 * The presigned POST: every field first, the file last. It goes to storage,
 * not the API, so it carries no token or QRZA header, and the answer's body is
 * never read.
 */
export async function postToStorage(
  upload: Pick<Upload, "url" | "fields">,
  image: LocalImage,
  signal?: AbortSignal,
): Promise<void> {
  if (signal?.aborted) throw new AbortedError();
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, STORAGE_TIMEOUT_MS);
  const onAbort = () => controller.abort();
  signal?.addEventListener("abort", onAbort);

  let ok: boolean;
  let status: number;
  try {
    const form = new FormData();
    for (const [name, value] of Object.entries(upload.fields)) form.append(name, value);
    // expo/fetch reads an expo-file-system File as the part's bytes.
    form.append("file", new File(image.uri) as unknown as Blob);
    ({ ok, status } = await fetch(upload.url, {
      method: "POST",
      body: form,
      signal: controller.signal,
      credentials: "omit",
    }));
  } catch {
    if (signal?.aborted) throw new AbortedError();
    throw new NetworkError(timedOut ? "timeout" : "network_unavailable");
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
  if (!ok) throw new ApiError(status, "upload_failed", null);
}

function wait(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new AbortedError());
      return;
    }
    const onAbort = () => {
      clearTimeout(timer);
      reject(new AbortedError());
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    signal?.addEventListener("abort", onAbort);
  });
}

const hasCode = (error: unknown, code: string) => error instanceof ApiError && error.code === code;

/** A failure that says nothing about the file, so trying again may work. */
const isTransient = (error: unknown) =>
  error instanceof NetworkError ||
  (error instanceof ApiError && (error.status === 429 || error.status >= 500));

/** True when attached, including by an earlier try whose answer was lost. */
async function tryAttach(
  workspaceId: string,
  target: AttachTarget | PictureTarget,
  fileId: string,
  signal?: AbortSignal,
): Promise<boolean> {
  try {
    await attachFile(workspaceId, target, fileId, signal);
    return true;
  } catch (error) {
    if (hasCode(error, "already_attached")) return true;
    throw error;
  }
}

/** Attach an uploaded file, waiting for the worker to finish checking it. */
export async function resumeAttach(
  workspaceId: string,
  target: AttachTarget | PictureTarget,
  fileId: string,
  signal?: AbortSignal,
): Promise<UploadOutcome> {
  try {
    for (let attempt = 0; ; attempt += 1) {
      try {
        await tryAttach(workspaceId, target, fileId, signal);
        return { status: "attached", fileId };
      } catch (error) {
        if (!hasCode(error, "file_not_ready") && !(error instanceof NetworkError)) throw error;
      }
      if (attempt >= ATTACH_RETRY_MS.length) break;
      await wait(ATTACH_RETRY_MS[attempt], signal);
    }
    // The attach call answers file_not_ready for a slow check and for a
    // refused file; completing again tells them apart.
    try {
      await completeUpload(workspaceId, fileId, signal);
      return { status: "waiting", fileId, error: null };
    } catch (error) {
      if (!hasCode(error, "file_already_checked")) throw error;
    }
    try {
      await tryAttach(workspaceId, target, fileId, signal);
      return { status: "attached", fileId };
    } catch (error) {
      if (hasCode(error, "file_not_ready")) return { status: "refused" };
      throw error;
    }
  } catch (error) {
    if (isTransient(error)) return { status: "waiting", fileId, error };
    throw error;
  }
}

/** Request, store, complete and attach one image. */
export async function uploadAndAttach(options: {
  workspaceId: string;
  purpose: UploadPurpose;
  target: AttachTarget | PictureTarget;
  image: LocalImage;
  signal?: AbortSignal;
  onStage?: (stage: UploadStage) => void;
}): Promise<UploadOutcome> {
  const { workspaceId, purpose, target, image, signal, onStage } = options;
  onStage?.("uploading");
  const upload = await requestUpload(
    workspaceId,
    { purpose, content_type: image.type, size_bytes: image.size },
    signal,
  );
  await postToStorage(upload, image, signal);
  try {
    await completeUpload(workspaceId, upload.file_id, signal);
  } catch (error) {
    if (isTransient(error)) return { status: "waiting", fileId: upload.file_id, error };
    throw error;
  }
  if (signal?.aborted) throw new AbortedError();
  onStage?.("checking");
  return resumeAttach(workspaceId, target, upload.file_id, signal);
}

/**
 * Where a picture is uploaded and what for. A profile picture belongs to no
 * organization, so it goes through the person's own workspace, which the API
 * lists first.
 */
export async function pictureUpload(
  target: PictureTarget,
  signal?: AbortSignal,
): Promise<{ workspaceId: string; purpose: UploadPurpose }> {
  if (target.kind === "logo") return { workspaceId: target.workspaceId, purpose: "workspace_logo" };
  if (target.kind === "group") return { workspaceId: target.workspaceId, purpose: "group_image" };
  const page = await session.authorized<{ data: { id: string; type: string }[] }>("/workspaces", {
    query: { limit: 1 },
    signal,
  });
  const own = page.data[0];
  if (own?.type !== "personal") throw new ApiError(200, "bad_response", null);
  return { workspaceId: own.id, purpose: "avatar" };
}

/** Go back to showing initials. */
export async function removePicture(target: PictureTarget, signal?: AbortSignal): Promise<void> {
  await session.authorized(picturePath(target), { method: "DELETE", signal });
}
