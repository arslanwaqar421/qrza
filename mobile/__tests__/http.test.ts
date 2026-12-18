import { ApiError, NetworkError, fieldMessages, messageFor } from "../src/api/errors";
import { buildUrl, request, segment } from "../src/api/http";

const fetchMock = jest.fn();

beforeEach(() => {
  globalThis.fetch = fetchMock as unknown as typeof fetch;
  fetchMock.mockReset();
});

function respond(status: number, body?: unknown) {
  fetchMock.mockResolvedValueOnce(
    new Response(body === undefined ? null : JSON.stringify(body), { status }),
  );
}

describe("buildUrl", () => {
  it("joins the API prefix, path and query, skipping undefined values", () => {
    expect(buildUrl("/workspaces", { limit: 50, offset: undefined })).toBe(
      "http://localhost:8000/api/v1/workspaces?limit=50",
    );
  });

  it("refuses paths that could point elsewhere", () => {
    expect(() => buildUrl("evil.example.com/x")).toThrow();
  });

  it("encodes path segments", () => {
    expect(segment("../admin?x")).toBe("..%2Fadmin%3Fx");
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
    expect(fieldMessages(error)).toEqual({ email: "must be a valid email address" });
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
});

describe("messageFor", () => {
  it("never shows the server's detail text", () => {
    expect(messageFor(new ApiError(500, "internal_error", "stack trace here"))).toBe(
      "Something went wrong. Try again.",
    );
  });

  it("explains known codes", () => {
    expect(messageFor(new ApiError(401, "invalid_credentials", null))).toBe(
      "The email or password is incorrect.",
    );
  });
});
