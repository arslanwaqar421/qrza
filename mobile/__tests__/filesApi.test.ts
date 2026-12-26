import { AbortedError, ApiError, NetworkError } from "../src/api/errors";
import {
  attachFile,
  detachReceipt,
  getFileUrl,
  type LocalImage,
  postToStorage,
  resumeAttach,
  STORAGE_TIMEOUT_MS,
  uploadAndAttach,
} from "../src/api/files";
import type { RequestOptions } from "../src/api/http";

const mockAuthorized = jest.fn(
  async (_path: string, _options: RequestOptions = {}): Promise<unknown> => undefined,
);
jest.mock("../src/auth/session", () => ({
  get session() {
    return { authorized: mockAuthorized };
  },
}));

type Init = { method: string; body: FormData; signal: AbortSignal; headers?: unknown };
const mockFetch = jest.fn(
  async (_url: string, _init: Init): Promise<{ ok: boolean; status: number }> => ({
    ok: true,
    status: 204,
  }),
);
jest.mock("expo/fetch", () => ({
  fetch: (url: string, init: Init) => mockFetch(url, init),
}));
jest.mock("expo-file-system", () => ({
  File: class {
    uri: string;
    constructor(mockUri: string) {
      this.uri = mockUri;
    }
  },
}));

/** Records appends in order, as expo/fetch sends them. */
class RecordingForm {
  parts: [string, unknown][] = [];
  append(name: string, value: unknown) {
    this.parts.push([name, value]);
  }
}
const realForm = globalThis.FormData;
beforeAll(() => {
  globalThis.FormData = RecordingForm as unknown as typeof FormData;
});
afterAll(() => {
  globalThis.FormData = realForm;
});
afterEach(() => {
  jest.useRealTimers();
  mockAuthorized.mockReset();
  mockFetch.mockReset();
  mockFetch.mockResolvedValue({ ok: true, status: 204 });
});

const image: LocalImage = { uri: "file:///cache/r.jpg", type: "image/jpeg", size: 2048 };
const upload = {
  file_id: "f1",
  url: "https://storage.example/bucket",
  fields: { key: "k", "Content-Type": "image/jpeg", policy: "p" },
  expires_at: "2026-12-24T00:05:00Z",
};
const target = { kind: "expenses" as const, id: "e1" };
const refusal = (code: string, status = 409) => new ApiError(status, code, null);

const ATTACH = "/workspaces/w1/expenses/e1/attachments";
const COMPLETE = "/workspaces/w1/uploads/f1/complete";

/** Answers the API: each attach and complete call takes the next of its list. */
function serve(attach: (ApiError | NetworkError | null)[], complete: (ApiError | null)[] = []) {
  let attaches = 0;
  let completes = 0;
  mockAuthorized.mockImplementation(async (path: string) => {
    if (path === "/workspaces/w1/uploads") return upload;
    const list = path === COMPLETE ? complete : attach;
    const index = path === COMPLETE ? completes++ : attaches++;
    const failure = list[Math.min(index, list.length - 1)];
    if (failure) throw failure;
    return {};
  });
}
const calls = (path: string) => mockAuthorized.mock.calls.filter((call) => call[0] === path);

const run = (signal?: AbortSignal) =>
  uploadAndAttach({ workspaceId: "w1", purpose: "expense_receipt", target, image, signal });

describe("requests", () => {
  it("asks for a link, attaches and detaches", async () => {
    mockAuthorized.mockResolvedValue({});
    await getFileUrl("w1", "f1");
    await attachFile("w1", target, "f1");
    await detachReceipt("w1", "e1", "f1");
    expect(mockAuthorized.mock.calls).toEqual([
      ["/workspaces/w1/files/f1/url", { signal: undefined }],
      [ATTACH, { method: "POST", body: { file_id: "f1" }, signal: undefined }],
      [`${ATTACH}/f1`, { method: "DELETE", signal: undefined }],
    ]);
  });

  it("uploads, completes and attaches", async () => {
    serve([null]);
    await expect(run()).resolves.toEqual({ status: "attached", fileId: "f1" });
    expect(mockAuthorized.mock.calls.map((call) => [call[0], call[1]?.body])).toEqual([
      [
        "/workspaces/w1/uploads",
        { purpose: "expense_receipt", content_type: "image/jpeg", size_bytes: 2048 },
      ],
      [COMPLETE, undefined],
      [ATTACH, { file_id: "f1" }],
    ]);
  });
});

describe("the storage POST", () => {
  it("sends every field, then the file, with no header of ours", async () => {
    await postToStorage(upload, image);
    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe(upload.url);
    expect(init.method).toBe("POST");
    expect(init.headers).toBeUndefined();
    const parts = (init.body as unknown as RecordingForm).parts;
    expect(parts.map(([name]) => name)).toEqual(["key", "Content-Type", "policy", "file"]);
    expect(parts[3][1]).toMatchObject({ uri: image.uri });
  });

  it("fails on a non-2xx answer without naming the URL", async () => {
    mockFetch.mockResolvedValue({ ok: false, status: 403 });
    const error = await postToStorage(upload, image).catch((e: unknown) => e);
    expect(error).toMatchObject({ code: "upload_failed", status: 403, message: "upload_failed" });
  });

  const hang = (_url: string, init: Init) =>
    new Promise<never>((_resolve, reject) => {
      init.signal.addEventListener("abort", () => reject(new Error("file:///secret")));
    });

  it("times out after 60 seconds", async () => {
    jest.useFakeTimers();
    mockFetch.mockImplementation(hang);
    const result = postToStorage(upload, image).catch((e: unknown) => e);
    await jest.advanceTimersByTimeAsync(STORAGE_TIMEOUT_MS);
    await expect(result).resolves.toMatchObject({ name: "NetworkError", message: "timeout" });
  });

  it("can be aborted", async () => {
    mockFetch.mockImplementation(hang);
    const controller = new AbortController();
    const result = postToStorage(upload, image, controller.signal).catch((e: unknown) => e);
    controller.abort();
    await expect(result).resolves.toBeInstanceOf(AbortedError);
  });
});

describe("waiting for the check", () => {
  const notReady = refusal("file_not_ready");

  it("retries after 1, 2, 4, 8 and 15 seconds", async () => {
    jest.useFakeTimers();
    serve([notReady, notReady, notReady, notReady, notReady, null]);
    const result = run();
    await jest.advanceTimersByTimeAsync(0);
    expect(calls(ATTACH)).toHaveLength(1);
    let count = 1;
    for (const ms of [1000, 2000, 4000, 8000, 15000]) {
      await jest.advanceTimersByTimeAsync(ms - 1);
      expect(calls(ATTACH)).toHaveLength(count);
      await jest.advanceTimersByTimeAsync(1);
      expect(calls(ATTACH)).toHaveLength(++count);
    }
    await expect(result).resolves.toEqual({ status: "attached", fileId: "f1" });
  });

  it("says refused when the check finished and the file still isn't ready", async () => {
    jest.useFakeTimers();
    serve([notReady], [null, refusal("file_already_checked")]);
    const result = run();
    await jest.advanceTimersByTimeAsync(30_000);
    await expect(result).resolves.toEqual({ status: "refused" });
    expect(calls(ATTACH)).toHaveLength(7);
  });

  it("is still waiting while the check runs, and resumes without uploading again", async () => {
    jest.useFakeTimers();
    serve([notReady]);
    const result = run();
    await jest.advanceTimersByTimeAsync(30_000);
    await expect(result).resolves.toEqual({ status: "waiting", fileId: "f1", error: null });
    mockAuthorized.mockClear();
    mockFetch.mockClear();
    serve([null]);
    await expect(resumeAttach("w1", target, "f1")).resolves.toEqual({ status: "attached", fileId: "f1" });
    expect(mockAuthorized.mock.calls.map((call) => call[0])).toEqual([ATTACH]);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("counts already_attached after a lost reply as success", async () => {
    jest.useFakeTimers();
    serve([new NetworkError(), refusal("already_attached")]);
    const result = run();
    await jest.advanceTimersByTimeAsync(1000);
    await expect(result).resolves.toEqual({ status: "attached", fileId: "f1" });
  });

  it("passes on other refusals", async () => {
    serve([refusal("attachment_limit_reached")]);
    await expect(run()).rejects.toMatchObject({ code: "attachment_limit_reached" });
  });

  it("stops when aborted between tries", async () => {
    jest.useFakeTimers();
    serve([notReady]);
    const controller = new AbortController();
    const result = run(controller.signal).catch((e: unknown) => e);
    await jest.advanceTimersByTimeAsync(500);
    controller.abort();
    await expect(result).resolves.toBeInstanceOf(AbortedError);
    await jest.advanceTimersByTimeAsync(60_000);
    expect(calls(ATTACH)).toHaveLength(1);
  });
});
