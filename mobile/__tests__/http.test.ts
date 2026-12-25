import { AbortedError, ApiError, NetworkError, failedFields, messageFor } from "../src/api/errors";
import {
  REFRESH_TIMEOUT_MS,
  REQUEST_TIMEOUT_MS,
  buildUrl,
  request,
  segment,
} from "../src/api/http";

const fetchMock = jest.fn();

beforeEach(() => {
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  fetchMock.mockReset();
});

afterEach(() => {
  jest.useRealTimers();
});

/** A promise that rejects as fetch does once the request's signal aborts. */
function untilAborted(signal: AbortSignal): Promise<never> {
  return new Promise((_, reject) => {
    if (signal.aborted) reject(new Error("AbortError"));
    signal.addEventListener("abort", () => reject(new Error("AbortError")));
  });
}

function respond(status: number, body?: unknown) {
  fetchMock.mockResolvedValueOnce(
    new Response(body === undefined ? null : JSON.stringify(body), { status }),
  );
}

describe("buildUrl", () => {
  it("joins the API prefix, path and query, skipping undefined values", () => {
    expect(buildUrl("/workspaces", { limit: 50, cursor: undefined })).toBe(
      "http://localhost:8000/api/v1/workspaces?limit=50",
    );
  });

  it("refuses paths that could point elsewhere", () => {
    expect(() => buildUrl("evil.example.com/x")).toThrow();
  });

  it("encodes path segments", () => {
    expect(segment("../admin?x")).toBe("..%2Fadmin%3Fx");
    // Dot segments would be normalised away by the URL parser.
    expect(() => segment("..")).toThrow("invalid path segment");
    expect(() => segment(".")).toThrow("invalid path segment");
    expect(() => segment("")).toThrow("invalid path segment");
  });
});

describe("request", () => {
  it("sends JSON with the bearer token and no cookies", async () => {
    respond(200, { ok: true });
    await expect(
      request("/me", { method: "POST", body: { a: 1 }, accessToken: "tkn" }),
    ).resolves.toEqual({ ok: true });
    const [, init] = fetchMock.mock.calls[0];
    expect(init.method).toBe("POST");
    expect(init.body).toBe('{"a":1}');
    expect(init.credentials).toBe("omit");
    expect(init.headers).toMatchObject({
      Authorization: "Bearer tkn",
      "Content-Type": "application/json",
    });
  });

  it("sends an Idempotency-Key only when one is given", async () => {
    respond(201, { id: "s1" });
    await request("/workspaces/w1/settlements", {
      method: "POST",
      body: {},
      idempotencyKey: "k_0123456789abcdef",
    });
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({
      "Idempotency-Key": "k_0123456789abcdef",
    });
    respond(200, { ok: true });
    await request("/me");
    expect(fetchMock.mock.calls[1][1].headers).not.toHaveProperty("Idempotency-Key");
  });

  it("answers undefined for a 202 with no body", async () => {
    respond(202);
    await expect(request("/auth/password/forgot", { method: "POST", body: {} })).resolves.toBeUndefined();
  });

  it("still reads a 202 that carries a body", async () => {
    respond(202, { id: "x" });
    await expect(request("/x", { method: "POST" })).resolves.toEqual({ id: "x" });
  });

  it("answers undefined for 204", async () => {
    respond(204);
    await expect(request("/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });

  it("turns Problem Details into ApiError with field errors", async () => {
    respond(422, {
      status: 422,
      code: "validation_failed",
      errors: [{ pointer: "/email", message: "must be a valid email address" }, { bad: 1 }],
      request_id: "req-1",
    });
    const error = (await request("/auth/register", { method: "POST", body: {} }).catch(
      (e: unknown) => e,
    )) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("validation_failed");
    expect(error.requestId).toBe("req-1");
    expect(failedFields(error)).toEqual(["email"]);
  });

  it("gives a code even when the error body is not JSON", async () => {
    fetchMock.mockResolvedValueOnce(new Response("<html>bad gateway</html>", { status: 502 }));
    const error = await request("/me").catch((e) => e);
    expect(error).toMatchObject({ status: 502, code: "http_502" });
  });

  it("turns a failed fetch into NetworkError", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Network request failed"));
    await expect(request("/me")).rejects.toBeInstanceOf(NetworkError);
  });

  it.each([
    ["empty", null],
    ["not JSON", "<html>ok</html>"],
  ])("refuses a success whose body is %s", async (_, body) => {
    fetchMock.mockResolvedValueOnce(new Response(body, { status: 200 }));
    await expect(request("/me")).rejects.toMatchObject({ status: 200, code: "bad_response" });
  });

  it("turns a body that fails to read into NetworkError", async () => {
    fetchMock.mockResolvedValueOnce({
      status: 200,
      ok: true,
      text: () => Promise.reject(new TypeError("connection reset")),
    });
    await expect(request("/me")).rejects.toBeInstanceOf(NetworkError);
  });

  it("times out a request that never answers", async () => {
    jest.useFakeTimers();
    fetchMock.mockImplementationOnce((_url: string, init: RequestInit) =>
      untilAborted(init.signal!),
    );
    const pending = request("/me");
    jest.advanceTimersByTime(REQUEST_TIMEOUT_MS);
    await expect(pending).rejects.toEqual(new NetworkError("timeout"));
  });

  it("lets a request ask for a longer timeout", async () => {
    jest.useFakeTimers();
    let aborted = false;
    fetchMock.mockImplementationOnce((_url: string, init: RequestInit) => {
      init.signal!.addEventListener("abort", () => {
        aborted = true;
      });
      return untilAborted(init.signal!);
    });
    const pending = request("/auth/refresh", { method: "POST", timeoutMs: REFRESH_TIMEOUT_MS });
    jest.advanceTimersByTime(REQUEST_TIMEOUT_MS);
    expect(aborted).toBe(false);
    jest.advanceTimersByTime(REFRESH_TIMEOUT_MS - REQUEST_TIMEOUT_MS);
    await expect(pending).rejects.toEqual(new NetworkError("timeout"));
  });

  it("keeps the timeout running while the body is read", async () => {
    jest.useFakeTimers();
    fetchMock.mockImplementationOnce(async (_url: string, init: RequestInit) => ({
      status: 200,
      ok: true,
      text: () => untilAborted(init.signal!),
    }));
    const pending = request("/me");
    await Promise.resolve();
    jest.advanceTimersByTime(REQUEST_TIMEOUT_MS);
    await expect(pending).rejects.toEqual(new NetworkError("timeout"));
  });

  it("throws AbortedError when the caller cancels", async () => {
    fetchMock.mockImplementationOnce((_url: string, init: RequestInit) =>
      untilAborted(init.signal!),
    );
    const controller = new AbortController();
    const pending = request("/me", { signal: controller.signal });
    controller.abort();
    await expect(pending).rejects.toBeInstanceOf(AbortedError);
  });

  it("does not fetch at all when the signal is already aborted", async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(request("/me", { signal: controller.signal })).rejects.toBeInstanceOf(
      AbortedError,
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("messageFor", () => {
  it("never shows the server's detail text", () => {
    expect(messageFor(new ApiError(500, "internal_error", "stack trace here"))).toBe(
      "Something went wrong. Try again.",
    );
  });

  it("falls back for codes that look like object properties", () => {
    expect(messageFor(new ApiError(400, "constructor", null))).toBe(
      "Something went wrong. Try again.",
    );
  });

  it("has a quiet message for a cancelled request", () => {
    expect(messageFor(new AbortedError())).toBe("Cancelled.");
  });

  it("explains known codes", () => {
    expect(messageFor(new ApiError(401, "invalid_credentials", null))).toBe(
      "The email or password is incorrect.",
    );
  });
});

describe("an image answer", () => {
  const image = (type: string) =>
    new Response(new Uint8Array([1, 2, 3]), { status: 200, headers: { "content-type": type } });

  beforeEach(() => {
    globalThis.FileReader = class {
      result: string | null = null;
      onload: (() => void) | null = null;
      readAsDataURL(blob: Blob) {
        void blob.arrayBuffer().then((bytes) => {
          this.result = `data:;base64,${btoa(String.fromCharCode(...new Uint8Array(bytes)))}`;
          this.onload?.();
        });
      }
    } as unknown as typeof FileReader;
  });

  it("becomes a data URI of its own type", async () => {
    fetchMock.mockResolvedValueOnce(image("image/webp"));
    await expect(request("/pictures/p1", { image: true })).resolves.toBe(
      "data:image/webp;base64,AQID",
    );
  });

  it("is refused when it isn't an image", async () => {
    fetchMock.mockResolvedValueOnce(image("text/html"));
    await expect(request("/pictures/p1", { image: true })).rejects.toMatchObject({
      code: "bad_response",
    });
  });

  it("still carries the API's refusal", async () => {
    respond(404, { code: "picture_not_found" });
    await expect(request("/pictures/p1", { image: true })).rejects.toMatchObject({
      status: 404,
      code: "picture_not_found",
    });
  });
});
