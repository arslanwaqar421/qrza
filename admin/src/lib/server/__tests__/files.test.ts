import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it } from "vitest";

import { GET as download } from "@/app/api/files/[workspaceId]/[fileId]/route";
import { GET as picture } from "@/app/api/pictures/[pictureId]/route";
import { POST as upload } from "@/app/api/files/upload/route";

import { MAX_FILE_BYTES, sniffImageType } from "../files";
import { resetRefreshState } from "../refresh";
import { authHeader, json, mockApi, ORIGIN, PAIR, request } from "./helpers";

const WS = "6f1c2b9e-1d4a-4c39-9d8e-2a6b5c4d3e21";
const FILE = "3b8f2c4d-5e6a-4b7c-8d9e-0f1a2b3c4d5e";
const PRESIGNED = "http://storage.test/bucket?X-Amz-Signature=secret-signature";
const COOKIES = { qrza_at: "access-1", qrza_rt: "refresh-1" };

const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2, 3, 4, 5, 6, 7, 8]);
const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 0]);
const WEBP = new Uint8Array([0x52, 0x49, 0x46, 0x46, 9, 9, 9, 9, 0x57, 0x45, 0x42, 0x50]);
const PDF = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x34]);

beforeEach(() => resetRefreshState());

function formRequest(
  fields: Record<string, string | Blob | null>,
  headers: Record<string, string> = { origin: ORIGIN, "x-qrza-csrf": "1" },
  cookies: Record<string, string> | null = COOKIES,
): NextRequest {
  const form = new FormData();
  for (const [name, value] of Object.entries(fields)) if (value !== null) form.append(name, value);
  const all = new Headers(headers);
  if (cookies) all.set("cookie", Object.entries(cookies).map(([k, v]) => `${k}=${v}`).join("; "));
  return new NextRequest(`${ORIGIN}/api/files/upload`, { method: "POST", headers: all, body: form });
}

function fields(bytes: Uint8Array = JPEG, type = "image/jpeg") {
  return {
    workspace_id: WS,
    purpose: "expense_receipt",
    file: new File([bytes as BlobPart], "receipt.jpg", { type }),
  };
}

/** The API and storage as they answer a clean upload. */
function happyApi(onStorage?: (init: RequestInit) => void) {
  return mockApi((method, path, init) => {
    if (path === `/api/v1/workspaces/${WS}/uploads`) {
      return json(201, {
        file_id: FILE,
        url: "http://storage.test/bucket",
        fields: { key: "k1", policy: "p1" },
        expires_at: "2026-12-24T10:05:00Z",
      });
    }
    if (method === "POST" && path === "/bucket") {
      onStorage?.(init);
      return new Response(null, { status: 204 });
    }
    if (path === `/api/v1/workspaces/${WS}/uploads/${FILE}/complete`) return json(202, { file_id: FILE, status: "scanning" });
    return json(404, { code: "not_found" });
  });
}

describe("sniffImageType", () => {
  it("reads the type from the magic bytes", () => {
    expect(sniffImageType(JPEG)).toBe("image/jpeg");
    expect(sniffImageType(PNG)).toBe("image/png");
    expect(sniffImageType(WEBP)).toBe("image/webp");
    expect(sniffImageType(PDF)).toBeNull();
    expect(sniffImageType(new Uint8Array())).toBeNull();
  });
});

describe("POST /api/files/upload", () => {
  it("relays the file: request, storage form with the file last, complete", async () => {
    let storageForm: FormData | undefined;
    const api = happyApi((init) => {
      storageForm = init.body as FormData;
    });
    const response = await upload(formRequest(fields()));
    expect(response.status).toBe(201);
    expect(await response.json()).toEqual({ file_id: FILE });
    expect(api.requests.map((c) => `${c.method} ${c.path}`)).toEqual([
      `POST /api/v1/workspaces/${WS}/uploads`,
      "POST /bucket",
      `POST /api/v1/workspaces/${WS}/uploads/${FILE}/complete`,
    ]);
    expect(JSON.parse(String(api.requests[0].init.body))).toEqual({
      purpose: "expense_receipt",
      content_type: "image/jpeg",
      size_bytes: JPEG.byteLength,
    });
    expect(authHeader(api.requests[0].init)).toBe("Bearer access-1");
    // The storage call carries no token, and the file is the last part.
    expect(authHeader(api.requests[1].init)).toBeNull();
    expect([...storageForm!.keys()]).toEqual(["key", "policy", "file"]);
    expect(authHeader(api.requests[2].init)).toBe("Bearer access-1");
  });

  it("never returns Set-Cookie or the presigned URL", async () => {
    happyApi();
    const response = await upload(formRequest(fields()));
    expect(response.headers.getSetCookie()).toHaveLength(0);
    expect(JSON.stringify([...response.headers])).not.toContain("storage.test");
    expect(await response.text()).not.toContain("storage.test");
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("answers 401 without a session and calls nothing", async () => {
    const api = happyApi();
    const response = await upload(formRequest(fields(), undefined, null));
    expect(response.status).toBe(401);
    expect(api).not.toHaveBeenCalled();
  });

  it.each([
    ["a cross-origin post", { origin: "http://evil.test", "x-qrza-csrf": "1" }],
    ["a post without the CSRF header", { origin: ORIGIN }],
    ["a post with no origin information", { "x-qrza-csrf": "1" }],
  ])("answers 403 for %s", async (_name, headers) => {
    const api = happyApi();
    const response = await upload(formRequest(fields(), headers));
    expect(response.status).toBe(403);
    expect(api).not.toHaveBeenCalled();
  });

  it("answers 415 for a body that is not multipart", async () => {
    const api = happyApi();
    const response = await upload(
      request("/api/files/upload", {
        method: "POST",
        headers: { origin: ORIGIN, "x-qrza-csrf": "1", "content-type": "application/json" },
        cookies: COOKIES,
        body: "{}",
      }),
    );
    expect(response.status).toBe(415);
    expect(api).not.toHaveBeenCalled();
  });

  it("refuses a file over 10 MB with 413 before calling the API", async () => {
    const api = happyApi();
    const big = new Uint8Array(MAX_FILE_BYTES + 1);
    big.set(JPEG);
    const response = await upload(formRequest(fields(big)));
    expect(response.status).toBe(413);
    expect((await response.json()).code).toBe("file_too_large");
    expect(api).not.toHaveBeenCalled();
  });

  it("stops reading a body far over the cap", async () => {
    const api = happyApi();
    const huge = new Uint8Array(MAX_FILE_BYTES + 200_000);
    huge.set(JPEG);
    const response = await upload(formRequest(fields(huge)));
    expect(response.status).toBe(413);
    expect(api).not.toHaveBeenCalled();
  });

  it("accepts a file of exactly 10 MB", async () => {
    happyApi();
    const exact = new Uint8Array(MAX_FILE_BYTES);
    exact.set(JPEG);
    expect((await upload(formRequest(fields(exact)))).status).toBe(201);
  });

  it("refuses by the bytes, not the declared type", async () => {
    const api = happyApi();
    const response = await upload(formRequest(fields(PDF, "image/jpeg")));
    expect(response.status).toBe(415);
    expect((await response.json()).code).toBe("file_type_not_allowed");
    expect(api).not.toHaveBeenCalled();
  });

  it("refuses a declared type that disagrees with the bytes", async () => {
    const api = happyApi();
    expect((await upload(formRequest(fields(PNG, "image/jpeg")))).status).toBe(415);
    expect(api).not.toHaveBeenCalled();
  });

  it.each([
    ["a missing workspace", { ...fields(), workspace_id: null }, 404],
    ["a workspace id that is not a UUID", { ...fields(), workspace_id: "../x" }, 404],
    ["an unknown purpose", { ...fields(), purpose: "passport" }, 422],
    ["no file", { ...fields(), file: null }, 422],
    ["a file sent as text", { ...fields(), file: "text" }, 422],
  ])("refuses %s", async (_name, body, status) => {
    const api = happyApi();
    expect((await upload(formRequest(body))).status).toBe(status);
    expect(api).not.toHaveBeenCalled();
  });

  it("passes the API's refusal through unchanged and stops", async () => {
    const api = mockApi(() =>
      json(409, { type: "about:blank", status: 409, code: "storage_quota_exceeded" }, {
        "content-type": "application/problem+json",
        "set-cookie": "x=1",
        "x-request-id": "req-1",
      }),
    );
    const response = await upload(formRequest(fields()));
    expect(response.status).toBe(409);
    expect((await response.json()).code).toBe("storage_quota_exceeded");
    expect(response.headers.get("x-request-id")).toBe("req-1");
    expect(response.headers.getSetCookie()).toHaveLength(0);
    expect(api.requests).toHaveLength(1);
  });

  it("answers 502 when storage refuses the bytes, without completing", async () => {
    const api = mockApi((_method, path) =>
      path.endsWith("/uploads")
        ? json(201, { file_id: FILE, url: "http://storage.test/bucket", fields: {}, expires_at: "x" })
        : new Response("denied", { status: 403 }),
    );
    const response = await upload(formRequest(fields()));
    expect(response.status).toBe(502);
    expect((await response.json()).code).toBe("storage_unavailable");
    expect(api.requests.map((c) => c.path)).not.toContain(`/api/v1/workspaces/${WS}/uploads/${FILE}/complete`);
  });

  it("answers 502 for a presigned URL that is not http(s)", async () => {
    mockApi(() => json(201, { file_id: FILE, url: "file:///etc/passwd", fields: {}, expires_at: "x" }));
    expect((await upload(formRequest(fields()))).status).toBe(502);
  });

  it("passes the API's refusal to complete through", async () => {
    mockApi((_method, path) => {
      if (path.endsWith("/uploads")) return json(201, { file_id: FILE, url: "http://storage.test/b", fields: {}, expires_at: "x" });
      if (path === "/b") return new Response(null, { status: 204 });
      return json(410, { code: "upload_expired" }, { "content-type": "application/problem+json" });
    });
    const response = await upload(formRequest(fields()));
    expect(response.status).toBe(410);
    expect((await response.json()).code).toBe("upload_expired");
  });

  it("refreshes an expired session once and stores the new pair", async () => {
    const api = mockApi((method, path) => {
      if (path === "/api/v1/auth/refresh") return json(200, PAIR);
      if (path.endsWith("/uploads")) return json(201, { file_id: FILE, url: "http://storage.test/b", fields: {}, expires_at: "x" });
      if (method === "POST" && path === "/b") return new Response(null, { status: 204 });
      return json(202, { file_id: FILE, status: "scanning" });
    });
    const response = await upload(formRequest(fields(), undefined, { qrza_rt: "refresh-1" }));
    expect(response.status).toBe(201);
    expect(api.requests.filter((c) => c.path === "/api/v1/auth/refresh")).toHaveLength(1);
    expect(response.headers.getSetCookie().join("\n")).toContain("access-2");
    // Later calls use the new pair, not the spent refresh token.
    const complete = api.requests.find((c) => c.path.endsWith("/complete"))!;
    expect(authHeader(complete.init)).toBe("Bearer access-2");
  });
});

function downloadRequest(query = "", cookies: Record<string, string> | null = COOKIES) {
  return request(`/api/files/${WS}/${FILE}${query}`, { cookies: cookies ?? undefined });
}

function params(workspaceId = WS, fileId = FILE) {
  return { params: Promise.resolve({ workspaceId, fileId }) };
}

function downloadApi(stored: () => Response = () => new Response(JPEG, { headers: { "content-type": "image/jpeg" } })) {
  return mockApi((_method, path) => {
    if (path.startsWith(`/api/v1/workspaces/${WS}/files/${FILE}/url`)) {
      return json(200, { url: PRESIGNED, expires_at: "2026-12-24T10:05:00Z" });
    }
    if (path.startsWith("/bucket")) return stored();
    return json(404, { code: "not_found" });
  });
}

describe("GET /api/files/{workspaceId}/{fileId}", () => {
  it("streams the image with the safe headers", async () => {
    const api = downloadApi();
    const response = await download(downloadRequest(), params());
    expect(response.status).toBe(200);
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(JPEG);
    expect(response.headers.get("content-type")).toBe("image/jpeg");
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(response.headers.get("x-content-type-options")).toBe("nosniff");
    expect(response.headers.get("content-disposition")).toBe("inline");
    expect(api.requests[0].path).toBe(`/api/v1/workspaces/${WS}/files/${FILE}/url`);
    expect(authHeader(api.requests[0].init)).toBe("Bearer access-1");
    expect(authHeader(api.requests[1].init)).toBeNull();
  });

  it("passes oversight=true on and nothing else", async () => {
    const api = downloadApi();
    await download(downloadRequest("?oversight=true"), params());
    expect(api.requests[0].path).toBe(`/api/v1/workspaces/${WS}/files/${FILE}/url?oversight=true`);
    const other = downloadApi();
    await download(downloadRequest("?oversight=false"), params());
    expect(other.requests[0].path).toBe(`/api/v1/workspaces/${WS}/files/${FILE}/url`);
  });

  it("never reveals the presigned URL or sets cookies", async () => {
    downloadApi();
    const response = await download(downloadRequest(), params());
    await response.arrayBuffer();
    expect(JSON.stringify([...response.headers])).not.toContain("storage.test");
    expect(JSON.stringify([...response.headers])).not.toContain("signature");
    expect(response.headers.getSetCookie()).toHaveLength(0);
  });

  it.each(["text/html", "image/svg+xml", "application/pdf", "application/octet-stream"])(
    "answers 502 for stored content of type %s",
    async (type) => {
      downloadApi(() => new Response("<script>alert(1)</script>", { headers: { "content-type": type } }));
      const response = await download(downloadRequest(), params());
      expect(response.status).toBe(502);
      expect(await response.text()).not.toContain("<script>");
    },
  );

  it("answers 502 when stored content has no type or storage fails", async () => {
    downloadApi(() => new Response(JPEG));
    expect((await download(downloadRequest(), params())).status).toBe(502);
    downloadApi(() => new Response("no", { status: 404, headers: { "content-type": "image/jpeg" } }));
    expect((await download(downloadRequest(), params())).status).toBe(502);
  });

  it("answers 502 for a stored file declaring more than 10 MB", async () => {
    downloadApi(
      () => new Response(JPEG, { headers: { "content-type": "image/png", "content-length": String(MAX_FILE_BYTES + 1) } }),
    );
    expect((await download(downloadRequest(), params())).status).toBe(502);
  });

  it("answers 401 without a session and calls nothing", async () => {
    const api = downloadApi();
    const response = await download(downloadRequest("", null), params());
    expect(response.status).toBe(401);
    expect(api).not.toHaveBeenCalled();
  });

  it.each([
    ["a workspace id that is not a UUID", "nope", FILE, ""],
    ["a file id that is not a UUID", WS, "..", ""],
    ["an oversight value that is not true or false", WS, FILE, "?oversight=maybe"],
  ])("answers 404 for %s", async (_name, workspaceId, fileId, query) => {
    const api = downloadApi();
    expect((await download(downloadRequest(query), params(workspaceId, fileId))).status).toBe(404);
    expect(api).not.toHaveBeenCalled();
  });

  it("passes the API's 409 file_not_ready and 404 through", async () => {
    mockApi(() => json(409, { code: "file_not_ready" }, { "content-type": "application/problem+json" }));
    const notReady = await download(downloadRequest(), params());
    expect(notReady.status).toBe(409);
    expect((await notReady.json()).code).toBe("file_not_ready");
    mockApi(() => json(404, { code: "file_not_found" }, { "content-type": "application/problem+json" }));
    expect((await download(downloadRequest(), params())).status).toBe(404);
  });
});

describe("GET /api/pictures/{id}", () => {
  const get = (id = FILE, cookies: Record<string, string> = COOKIES) =>
    picture(request(`/api/pictures/${id}`, { cookies }), { params: Promise.resolve({ pictureId: id }) });
  const answer = (type = "image/webp") =>
    mockApi(() => new Response(WEBP as BodyInit, { status: 200, headers: { "content-type": type, "set-cookie": "x=1" } }));

  it("streams the picture, which the browser may keep", async () => {
    const api = answer();
    const response = await get();
    expect(response.status).toBe(200);
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(WEBP);
    expect(response.headers.get("content-type")).toBe("image/webp");
    expect(response.headers.get("cache-control")).toBe("private, max-age=86400, immutable");
    expect(response.headers.get("x-content-type-options")).toBe("nosniff");
    expect(response.headers.get("set-cookie")).toBeNull();
    expect(api.requests.map((r) => r.path)).toEqual([`/api/v1/pictures/${FILE}`]);
    expect(authHeader(api.requests[0].init)).toBe("Bearer access-1");
  });

  it("answers 401 without a session and 404 for an id that is not one, calling nothing", async () => {
    const api = answer();
    expect((await get(FILE, {})).status).toBe(401);
    expect((await get("..")).status).toBe(404);
    expect(api).not.toHaveBeenCalled();
  });

  it("passes the API's 404 through and refuses anything but an image", async () => {
    mockApi(() => json(404, { code: "picture_not_found" }));
    expect((await get()).status).toBe(404);
    answer("text/html");
    expect((await get()).status).toBe(502);
  });

  it("does not let the browser keep an answer that stores a refreshed session", async () => {
    mockApi((_method, path) =>
      path === "/api/v1/auth/refresh"
        ? json(200, PAIR)
        : new Response(WEBP as BodyInit, { status: 200, headers: { "content-type": "image/webp" } }),
    );
    const response = await get(FILE, { qrza_rt: "refresh-1" });
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(response.headers.get("set-cookie")).toContain("qrza_at=");
  });
});
