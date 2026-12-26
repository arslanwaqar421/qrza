/**
 * The one place the app talks HTTP to the QRZA API.
 *
 * - Every request has a timeout and goes to API_URL + /api/v1, and says which
 *   app sent it (X-Client); an answer recommending an update is noted.
 * - JSON in, JSON out; Problem Details answers become ApiError, a success
 *   whose body is not JSON becomes ApiError "bad_response", anything that never
 *   answered in full (offline, timeout, a broken body) becomes NetworkError,
 *   and a request the caller cancelled becomes AbortedError.
 * - Nothing here logs: requests carry tokens and personal data.
 */

import { API_URL } from "../config";
import { noteClientUpdate, X_CLIENT } from "./client";
import { AbortedError, ApiError, type FieldError, NetworkError } from "./errors";

export const API_PREFIX = "/api/v1";
export const REQUEST_TIMEOUT_MS = 15_000;
/**
 * A refresh rotates the refresh token: if its answer is lost the new token is
 * lost with it, so it gets longer to answer than other requests.
 */
export const REFRESH_TIMEOUT_MS = 30_000;

export type HttpMethod = "GET" | "POST" | "PATCH" | "PUT" | "DELETE";

export type RequestOptions = {
  method?: HttpMethod;
  body?: unknown;
  accessToken?: string;
  query?: Record<string, string | number | boolean | undefined>;
  signal?: AbortSignal;
  /** Sent as If-Match, for writes that must apply only to the version last read. */
  ifMatch?: string;
  /** Sent as Idempotency-Key, so a retried write is applied once. */
  idempotencyKey?: string;
  /** The answer is an image, not JSON: resolves with it as a data URI. */
  image?: boolean;
  /** Overrides REQUEST_TIMEOUT_MS for this request. */
  timeoutMs?: number;
};

export function buildUrl(path: string, query?: RequestOptions["query"]): string {
  if (!path.startsWith("/")) throw new Error("API paths start with /");
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined) params.append(key, String(value));
  }
  const search = params.toString();
  return `${API_URL}${API_PREFIX}${path}${search ? `?${search}` : ""}`;
}

/**
 * Encode one path segment, so an id can never change the path it goes into.
 * "." and ".." (and an empty id) are refused: encoding leaves them as they
 * are, and a URL parser would then climb out of the intended path.
 */
export function segment(value: string): string {
  if (value === "" || value === "." || value === "..") {
    throw new Error("invalid path segment");
  }
  return encodeURIComponent(value);
}

function toFieldErrors(value: unknown): FieldError[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter(
      (item): item is FieldError =>
        typeof item === "object" &&
        item !== null &&
        typeof (item as FieldError).pointer === "string" &&
        typeof (item as FieldError).message === "string",
    )
    .slice(0, 50);
}

/** An image answer as a data URI, or null when it is not one of the types the API sends. */
async function readImage(response: Response): Promise<string | null> {
  const type = response.headers.get("content-type")?.split(";")[0].trim().toLowerCase() ?? "";
  if (!/^image\/(webp|png|jpeg)$/.test(type)) return null;
  const blob = await response.blob();
  const read = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("unreadable image"));
    reader.readAsDataURL(blob);
  });
  return `data:${type};base64,${read.slice(read.indexOf(",") + 1)}`;
}

function parseJson(text: string): unknown {
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const url = buildUrl(path, options.query);
  if (options.signal?.aborted) throw new AbortedError();

  // One controller for the timeout and the caller's signal, kept live until the
  // whole body has been read.
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, options.timeoutMs ?? REQUEST_TIMEOUT_MS);
  const onAbort = () => controller.abort();
  options.signal?.addEventListener("abort", onAbort);

  const headers: Record<string, string> = {
    Accept: options.image ? "image/webp, application/json" : "application/json",
  };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (options.accessToken) headers.Authorization = `Bearer ${options.accessToken}`;
  if (options.ifMatch !== undefined) headers["If-Match"] = options.ifMatch;
  if (options.idempotencyKey !== undefined) headers["Idempotency-Key"] = options.idempotencyKey;
  if (X_CLIENT !== null) headers["X-Client"] = X_CLIENT;

  let response: Response;
  let text = "";
  let image: string | null = null;
  try {
    response = await fetch(url, {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: controller.signal,
      credentials: "omit",
    });
    if (options.image && response.ok) image = await readImage(response);
    else if (response.status !== 204) text = await response.text();
  } catch {
    if (timedOut) throw new NetworkError("timeout");
    if (options.signal?.aborted) throw new AbortedError();
    throw new NetworkError("network_unavailable");
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", onAbort);
  }

  noteClientUpdate(response.headers.get("x-client-update"));

  // 204, and a 202 "accepted" that carries no body (mails sent in the
  // background), are answers with nothing to read.
  if (response.status === 204 || (response.status === 202 && text === "")) {
    return undefined as T;
  }
  const data = options.image && response.ok ? image : parseJson(text);
  if (response.ok) {
    // A success the app cannot read is not a success.
    if (data === null) throw new ApiError(response.status, "bad_response", null);
    return data as T;
  }

  const problem = (typeof data === "object" && data !== null ? data : {}) as Record<
    string,
    unknown
  >;
  throw new ApiError(
    response.status,
    typeof problem.code === "string" ? problem.code : `http_${response.status}`,
    typeof problem.detail === "string" ? problem.detail : null,
    toFieldErrors(problem.errors),
    typeof problem.request_id === "string" ? problem.request_id : null,
    problem.code === "account_deactivated" && typeof problem.reactivation_ticket === "string"
      ? problem.reactivation_ticket
      : null,
    problem.code === "account_deletion_requested" &&
      typeof problem.cancellation_ticket === "string"
      ? {
          ticket: problem.cancellation_ticket,
          deletionAt: typeof problem.deletion_at === "string" ? problem.deletion_at : null,
        }
      : null,
  );
}
