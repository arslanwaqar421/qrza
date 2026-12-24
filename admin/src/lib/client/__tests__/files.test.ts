import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api";
import {
  attachFile,
  checkFile,
  fileUrl,
  formatSize,
  MAX_FILE_BYTES,
  RETRY_DELAYS_MS,
  uploadAndAttach,
  uploadFile,
} from "../files";

const PATH = "/workspaces/w1/expenses/e1/attachments";
const FILE_ID = "3b8f2c4d-5e6a-4b7c-8d9e-0f1a2b3c4d5e";
const ATTACHMENT = { file_id: FILE_ID, content_type: "image/png", size_bytes: 3, attached_by: "me", attached_at: "x" };

afterEach(() => vi.restoreAllMocks());

function stub(answers: Response[]) {
  const calls: { url: string; init: RequestInit }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      calls.push({ url: String(input), init });
      return answers.shift() ?? Response.json({ code: "unexpected" }, { status: 500 });
    }),
  );
  return calls;
}

const notReady = () => Response.json({ code: "file_not_ready" }, { status: 409 });

describe("attachFile", () => {
  it("retries file_not_ready with growing waits, then succeeds", async () => {
    const calls = stub([notReady(), notReady(), notReady(), Response.json(ATTACHMENT, { status: 201 })]);
    const waits: number[] = [];
    const result = await attachFile(PATH, FILE_ID, { sleep: async (ms) => void waits.push(ms) });
    expect(result).toEqual(ATTACHMENT);
    expect(waits).toEqual([1000, 2000, 4000]);
    expect(calls).toHaveLength(4);
    expect(calls[0].url).toBe(`/api/bff${PATH}`);
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ file_id: FILE_ID });
  });

  it("waits about 30 seconds in all, then gives up with file_not_ready", async () => {
    const calls = stub(Array.from({ length: 10 }, notReady));
    const waits: number[] = [];
    const error = await attachFile(PATH, FILE_ID, { sleep: async (ms) => void waits.push(ms) }).catch((e) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("file_not_ready");
    expect(waits).toEqual(RETRY_DELAYS_MS);
    expect(waits.reduce((a, b) => a + b, 0)).toBe(30_000);
    expect(calls).toHaveLength(RETRY_DELAYS_MS.length + 1);
  });

  it("does not retry any other refusal", async () => {
    const calls = stub([Response.json({ code: "attachment_limit_reached" }, { status: 409 })]);
    const sleep = vi.fn();
    await expect(attachFile(PATH, FILE_ID, { sleep })).rejects.toMatchObject({ code: "attachment_limit_reached" });
    expect(calls).toHaveLength(1);
    expect(sleep).not.toHaveBeenCalled();
  });
});

describe("checkFile", () => {
  it("refuses a wrong type with 415 and an oversize file with 413", () => {
    expect(() => checkFile({ type: "application/pdf", size: 10 })).toThrowError(
      expect.objectContaining({ status: 415, code: "file_type_not_allowed" }),
    );
    expect(() => checkFile({ type: "image/png", size: MAX_FILE_BYTES + 1 })).toThrowError(
      expect.objectContaining({ status: 413, code: "file_too_large" }),
    );
    expect(() => checkFile({ type: "image/webp", size: MAX_FILE_BYTES })).not.toThrow();
  });
});

describe("uploadFile", () => {
  it("posts a multipart form with the CSRF header and returns the file id", async () => {
    const calls = stub([Response.json({ file_id: FILE_ID }, { status: 201 })]);
    const id = await uploadFile("w1", "expense_receipt", new File(["abc"], "a.png", { type: "image/png" }));
    expect(id).toBe(FILE_ID);
    expect(calls[0].url).toBe("/api/files/upload");
    expect(new Headers(calls[0].init.headers).get("x-qrza-csrf")).toBe("1");
    const form = calls[0].init.body as FormData;
    expect(form.get("workspace_id")).toBe("w1");
    expect(form.get("purpose")).toBe("expense_receipt");
    expect(form.get("file")).toBeInstanceOf(File);
  });

  it("sends nothing for a refused file", async () => {
    const calls = stub([]);
    await expect(uploadFile("w1", "expense_receipt", new File(["x"], "a.pdf", { type: "application/pdf" }))).rejects.toMatchObject(
      { code: "file_type_not_allowed" },
    );
    expect(calls).toHaveLength(0);
  });

  it("throws the API's problem", async () => {
    stub([Response.json({ code: "storage_quota_exceeded" }, { status: 409 })]);
    await expect(uploadFile("w1", "expense_receipt", new File(["x"], "a.png", { type: "image/png" }))).rejects.toMatchObject({
      status: 409,
      code: "storage_quota_exceeded",
    });
  });
});

describe("uploadAndAttach", () => {
  it("uploads, then attaches the new file", async () => {
    const calls = stub([
      Response.json({ file_id: FILE_ID }, { status: 201 }),
      Response.json(ATTACHMENT, { status: 201 }),
    ]);
    const result = await uploadAndAttach("w1", "expense_receipt", PATH, new File(["abc"], "a.png", { type: "image/png" }));
    expect(result).toEqual(ATTACHMENT);
    expect(calls.map((c) => c.url)).toEqual(["/api/files/upload", `/api/bff${PATH}`]);
  });
});

describe("helpers", () => {
  it("builds file urls and sizes", () => {
    expect(fileUrl("w1", "f1", false)).toBe("/api/files/w1/f1");
    expect(fileUrl("w1", "f1", true)).toBe("/api/files/w1/f1?oversight=true");
    expect(formatSize(500)).toBe("500 B");
    expect(formatSize(340 * 1024)).toBe("340 KB");
    expect(formatSize(2.1 * 1024 * 1024)).toBe("2.1 MB");
  });
});
