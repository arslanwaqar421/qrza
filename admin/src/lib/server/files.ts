import { NextResponse, type NextRequest } from "next/server";

import { TIMEOUT_MS } from "./backend";
import { readBodyBytes } from "./body";
import { clearTokens, readTokens, setTokens, type TokenPair } from "./cookies";
import { isSameOriginWrite } from "./csrf";
import { API_HEADERS, problem, relay } from "./problem";
import { callAsUser, callFailed } from "./session";

/** The API's limit per file (API spec 8.4); the API still makes the final decision. */
export const MAX_FILE_BYTES = 10 * 1024 * 1024;

/** Room above the file for the other form fields and the multipart framing. */
const BODY_SLACK_BYTES = 64 * 1024;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const PURPOSES = new Set(["expense_receipt", "settlement_proof", "avatar", "workspace_logo", "group_image"]);

/** Headers of an API answer passed back to the browser (no Set-Cookie, no URLs). */
const PASSED_HEADERS = ["content-type", "retry-after", "x-request-id"];

export const IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"] as const;
export type ImageType = (typeof IMAGE_TYPES)[number];

function startsWith(bytes: Uint8Array, signature: readonly number[], offset = 0): boolean {
  return signature.every((byte, index) => bytes[offset + index] === byte);
}

/** The image type the bytes really are (by magic number), or null for anything else. */
export function sniffImageType(bytes: Uint8Array): ImageType | null {
  if (startsWith(bytes, [0xff, 0xd8, 0xff])) return "image/jpeg";
  if (startsWith(bytes, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return "image/png";
  // WEBP: "RIFF" <size> "WEBP"
  if (startsWith(bytes, [0x52, 0x49, 0x46, 0x46]) && startsWith(bytes, [0x57, 0x45, 0x42, 0x50], 8)) {
    return "image/webp";
  }
  return null;
}

/** Sent with every image, so it can only ever be shown as one. */
const IMAGE_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "Content-Disposition": "inline",
  "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; sandbox",
};

/** Cookies for a pair the call had to refresh; the answer must carry them. */
function finish(response: NextResponse, refreshed: TokenPair | undefined): NextResponse {
  if (refreshed) setTokens(response, refreshed);
  return response;
}

function signedOut(): NextResponse {
  const response = problem(401, "unauthenticated");
  clearTokens(response);
  return response;
}

/**
 * A call as the user, or the answer to send instead. A refresh is recorded in
 * `session`: later calls use the new pair (the old refresh token is spent), and
 * whichever answer ends the request stores it.
 */
async function asUser(
  request: NextRequest,
  call: Parameters<typeof callAsUser>[1],
  session: { refreshed?: TokenPair },
): Promise<Response | NextResponse> {
  let result;
  try {
    result = await callAsUser(request, call, session.refreshed);
  } catch (error) {
    return callFailed(error);
  }
  if (result.refreshed) session.refreshed = result.refreshed;
  if (result.signedOut || !result.response) return signedOut();
  return result.response;
}

/** The API's refusal, in the BFF's shape: JSON or empty body only, safe headers only. */
async function passThrough(upstream: Response, refreshed: TokenPair | undefined): Promise<NextResponse> {
  try {
    return finish(await relay(upstream, PASSED_HEADERS), refreshed);
  } catch {
    return finish(problem(502, "api_unreachable"), refreshed);
  }
}

async function readJson(upstream: Response): Promise<Record<string, unknown> | null> {
  try {
    const body: unknown = await upstream.json();
    return typeof body === "object" && body !== null ? (body as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** A presigned URL from the API: http(s) only, so it can never be a file: or data: URL. */
function storageUrl(value: unknown): URL | null {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

function formFields(value: unknown): Record<string, string> | null {
  if (typeof value !== "object" || value === null) return null;
  const entries = Object.entries(value);
  return entries.every(([, v]) => typeof v === "string") ? (Object.fromEntries(entries) as Record<string, string>) : null;
}

/**
 * POST /api/files/upload: relay one image to storage through the admin server.
 *
 * The browser never talks to storage (the CSP is connect-src 'self' and the
 * bucket has no CORS rule), so the server asks the API for a presigned form,
 * posts the bytes to it, and tells the API the upload is complete. Answers
 * 201 {file_id}; the API's own refusals are passed through unchanged.
 */
export async function handleUpload(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginWrite(request)) return problem(403, "forbidden");
  const { access, refresh } = readTokens(request);
  if (!access && !refresh) return signedOut();

  if (!request.headers.get("content-type")?.toLowerCase().startsWith("multipart/form-data")) {
    return problem(415, "unsupported_media_type");
  }
  const bytes = await readBodyBytes(request, MAX_FILE_BYTES + BODY_SLACK_BYTES);
  if (bytes === null) return problem(413, "file_too_large");

  let form: FormData;
  try {
    form = await new Response(bytes, { headers: { "content-type": request.headers.get("content-type")! } }).formData();
  } catch {
    return problem(400, "malformed_request");
  }

  const workspaceId = form.get("workspace_id");
  if (typeof workspaceId !== "string" || !UUID.test(workspaceId)) return problem(404, "not_found");
  const purpose = form.get("purpose");
  if (typeof purpose !== "string" || !PURPOSES.has(purpose)) return problem(422, "validation_failed");
  const file = form.get("file");
  if (typeof file === "string" || file === null) return problem(422, "validation_failed");

  if (file.size > MAX_FILE_BYTES) return problem(413, "file_too_large");
  if (file.size === 0) return problem(422, "validation_failed");
  const content = new Uint8Array(await file.arrayBuffer());
  // The declared type is only a hint: the bytes decide, and the two must agree.
  const type = sniffImageType(content);
  if (type === null || (file.type !== "" && file.type !== type)) return problem(415, "file_type_not_allowed");

  // Set by whichever call has to refresh; later calls then use the new pair.
  const session: { refreshed?: TokenPair } = {};
  const base = `/workspaces/${workspaceId}`;

  const requested = await asUser(
    request,
    {
      method: "POST",
      path: `${base}/uploads`,
      body: JSON.stringify({ purpose, content_type: type, size_bytes: content.byteLength }),
      contentType: "application/json",
    },
    session,
  );
  if (requested instanceof NextResponse) return finish(requested, session.refreshed);
  if (requested.status !== 201) return passThrough(requested, session.refreshed);
  const grant = await readJson(requested);
  const url = storageUrl(grant?.url);
  const fields = formFields(grant?.fields);
  const fileId = typeof grant?.file_id === "string" && UUID.test(grant.file_id) ? grant.file_id : null;
  if (!url || !fields || !fileId) return finish(problem(502, "bad_upstream_response"), session.refreshed);

  // The presigned form: its fields first, the file as the last part, named "file".
  const outgoing = new FormData();
  for (const [name, value] of Object.entries(fields)) outgoing.append(name, value);
  outgoing.append("file", new Blob([content], { type }), "receipt");
  try {
    const stored = await fetch(url, {
      method: "POST",
      body: outgoing,
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS * 2),
    });
    await stored.body?.cancel();
    if (stored.status < 200 || stored.status >= 300) return finish(problem(502, "storage_unavailable"), session.refreshed);
  } catch {
    return finish(problem(502, "storage_unavailable"), session.refreshed);
  }

  const completed = await asUser(
    request,
    { method: "POST", path: `${base}/uploads/${fileId}/complete` },
    session,
  );
  if (completed instanceof NextResponse) return finish(completed, session.refreshed);
  if (completed.status !== 202) return passThrough(completed, session.refreshed);
  await completed.body?.cancel();

  return finish(
    NextResponse.json({ file_id: fileId }, { status: 201, headers: API_HEADERS }),
    session.refreshed,
  );
}

/**
 * GET /api/files/{workspaceId}/{fileId}?oversight=true|false: stream a ready
 * image to the browser. The API gives a short-lived download URL; the admin
 * server fetches it, so that URL never reaches the browser or a log.
 */
export async function handleDownload(
  request: NextRequest,
  workspaceId: string,
  fileId: string,
): Promise<NextResponse> {
  const { access, refresh } = readTokens(request);
  if (!access && !refresh) return signedOut();
  if (!UUID.test(workspaceId) || !UUID.test(fileId)) return problem(404, "not_found");
  const oversight = request.nextUrl.searchParams.get("oversight");
  if (oversight !== null && oversight !== "true" && oversight !== "false") return problem(404, "not_found");

  const session: { refreshed?: TokenPair } = {};
  const linked = await asUser(
    request,
    {
      method: "GET",
      path: `/workspaces/${workspaceId}/files/${fileId}/url`,
      search: oversight === "true" ? "?oversight=true" : "",
    },
    session,
  );
  if (linked instanceof NextResponse) return finish(linked, session.refreshed);
  if (linked.status !== 200) return passThrough(linked, session.refreshed);
  const url = storageUrl((await readJson(linked))?.url);
  if (!url) return finish(problem(502, "bad_upstream_response"), session.refreshed);

  let stored: Response;
  try {
    stored = await fetch(url, {
      method: "GET",
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS * 2),
    });
  } catch {
    return finish(problem(502, "storage_unavailable"), session.refreshed);
  }
  const type = stored.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  if (stored.status !== 200 || !type || !(IMAGE_TYPES as readonly string[]).includes(type)) {
    await stored.body?.cancel();
    return finish(problem(502, "bad_upstream_response"), session.refreshed);
  }
  const length = Number(stored.headers.get("content-length"));
  if (Number.isFinite(length) && length > MAX_FILE_BYTES) {
    await stored.body?.cancel();
    return finish(problem(502, "bad_upstream_response"), session.refreshed);
  }

  const headers = new Headers({ ...IMAGE_HEADERS, "Content-Type": type, "Cache-Control": "private, no-store" });
  if (Number.isFinite(length) && length > 0) headers.set("Content-Length", String(length));
  return finish(new NextResponse(stored.body, { status: 200, headers }), session.refreshed);
}

/**
 * GET /api/pictures/{id}: a profile picture, workspace logo or group image the user
 * may see. The API sends the bytes itself. An id always names the same picture (a new
 * one gets a new id), so the browser may keep it.
 */
export async function handlePicture(request: NextRequest, pictureId: string): Promise<NextResponse> {
  const { access, refresh } = readTokens(request);
  if (!access && !refresh) return signedOut();
  if (!UUID.test(pictureId)) return problem(404, "not_found");

  const session: { refreshed?: TokenPair } = {};
  const found = await asUser(request, { method: "GET", path: `/pictures/${pictureId}` }, session);
  if (found instanceof NextResponse) return finish(found, session.refreshed);
  if (found.status !== 200) return passThrough(found, session.refreshed);
  const type = found.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  if (!type || !(IMAGE_TYPES as readonly string[]).includes(type)) {
    await found.body?.cancel();
    return finish(problem(502, "bad_upstream_response"), session.refreshed);
  }
  // An answer that stores a refreshed session is never kept.
  const cache = session.refreshed ? "private, no-store" : "private, max-age=86400, immutable";
  const headers = new Headers({ ...IMAGE_HEADERS, "Content-Type": type, "Cache-Control": cache });
  return finish(new NextResponse(found.body, { status: 200, headers }), session.refreshed);
}
