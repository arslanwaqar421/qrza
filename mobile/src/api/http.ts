/**
 * The one place the app talks HTTP to the QRZA API.
 *
 * - Every request has a timeout and goes to API_URL + /api/v1.
 * - JSON in, JSON out; Problem Details answers become ApiError, anything that
 *   never answered becomes NetworkError.
 * - Nothing here logs: requests carry tokens and personal data.
 */

import { API_URL } from "../config";
import { ApiError, type FieldError, NetworkError } from "./errors";

export const API_PREFIX = "/api/v1";
export const REQUEST_TIMEOUT_MS = 15_000;

export type HttpMethod = "GET" | "POST" | "PATCH" | "PUT" | "DELETE";

export type RequestOptions = {
  method?: HttpMethod;
  body?: unknown;
  accessToken?: string;
  query?: Record<string, string | number | boolean | undefined>;
  signal?: AbortSignal;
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

/** Encode one path segment, so an id can never change the path it goes into. */
export function segment(value: string): string {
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

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  const onAbort = () => controller.abort();
  options.signal?.addEventListener("abort", onAbort);

  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (options.accessToken) headers.Authorization = `Bearer ${options.accessToken}`;

  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: controller.signal,
      credentials: "omit",
    });
  } catch {
    throw new NetworkError(options.signal?.aborted ? "aborted" : "network_unavailable");
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener("abort", onAbort);
  }

  if (response.status === 204) return undefined as T;
  const data = await readJson(response);
  if (response.ok) return data as T;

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
  );
}
