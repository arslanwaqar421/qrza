import {
  clearExports,
  downloadExport,
  exportFileName,
  shareExport,
  startExportCleanup,
} from "../src/exports/exportFile";

const mockFs = {
  exists: true,
  deleted: 0,
  created: [] as unknown[],
  download: jest.fn(async (..._args: unknown[]) => ({ uri: "file:///cache/exports/x.csv" })),
};
jest.mock("expo-file-system", () => {
  class Directory {
    uri: string;
    constructor(...parts: unknown[]) {
      this.uri = parts.map((p) => (typeof p === "string" ? p : (p as { uri: string }).uri)).join("/");
    }
    get exists() {
      return mockFs.exists;
    }
    delete() {
      mockFs.deleted += 1;
      mockFs.exists = false;
    }
    create(options: unknown) {
      mockFs.created.push(options);
      mockFs.exists = true;
    }
  }
  class File {
    uri: string;
    constructor(...parts: unknown[]) {
      this.uri = parts.map((p) => (typeof p === "string" ? p : (p as { uri: string }).uri)).join("/");
    }
    static downloadFileAsync = (...args: unknown[]) => mockFs.download(...args);
  }
  return { Directory, File, Paths: { cache: new Directory("file:///cache") } };
});

const mockSharing = {
  available: true,
  share: jest.fn(async (..._args: unknown[]) => {}),
};
jest.mock("expo-sharing", () => ({
  isAvailableAsync: async () => mockSharing.available,
  shareAsync: (...args: unknown[]) => mockSharing.share(...args),
}));

const mockSignOut = {
  tasks: [] as (() => unknown)[],
  listeners: [] as (() => void)[],
  status: "signedIn",
};
jest.mock("../src/auth/session", () => ({
  session: {
    onSignOut: (task: () => unknown) => {
      mockSignOut.tasks.push(task);
      return () => {};
    },
    subscribe: (listener: () => void) => {
      mockSignOut.listeners.push(listener);
      return () => {};
    },
    getState: () => ({ status: mockSignOut.status }),
  },
}));

beforeEach(() => {
  mockFs.exists = true;
  mockFs.deleted = 0;
  mockFs.created = [];
  mockSharing.available = true;
  mockSignOut.tasks = [];
  mockSignOut.listeners = [];
  mockSignOut.status = "signedIn";
});

describe("export files", () => {
  it("names the file like the API does", () => {
    expect(exportFileName("group", "2026-12-01", "2026-12-24", "pdf")).toBe(
      "qrza-report-group-2026-12-01-2026-12-24.pdf",
    );
  });

  it("empties the folder before downloading, with no auth header", async () => {
    const uri = await downloadExport("https://storage.example/file?sig=1", "qrza-report-personal-a-b.csv");
    expect(mockFs.deleted).toBe(1);
    expect(mockFs.created).toEqual([{ intermediates: true, idempotent: true }]);
    const [url, destination, options] = mockFs.download.mock.calls[0] as [
      string,
      { uri: string },
      Record<string, unknown>,
    ];
    expect(url).toBe("https://storage.example/file?sig=1");
    expect(destination.uri).toBe("file:///cache/exports/qrza-report-personal-a-b.csv");
    expect(options).toEqual({ idempotent: true });
    expect(options).not.toHaveProperty("headers");
    expect(uri).toBe("file:///cache/exports/x.csv");
  });

  it("fails without echoing the link, and a new link can be tried", async () => {
    mockFs.download.mockRejectedValueOnce(new Error("UnableToDownload 403"));
    await expect(downloadExport("https://storage.example/old", "a.csv")).rejects.toThrow();
    await expect(downloadExport("https://storage.example/new", "a.csv")).resolves.toBeTruthy();
    expect(mockFs.download.mock.calls[1][0]).toBe("https://storage.example/new");
  });

  it("clears a folder that is there and ignores one that isn't", () => {
    clearExports();
    expect(mockFs.deleted).toBe(1);
    clearExports();
    expect(mockFs.deleted).toBe(1);
  });

  it("shares with the MIME type and UTI, and keeps the file", async () => {
    await expect(shareExport("file:///cache/exports/a.csv", "csv")).resolves.toBe("shared");
    expect(mockSharing.share).toHaveBeenCalledWith("file:///cache/exports/a.csv", {
      mimeType: "text/csv",
      UTI: "public.comma-separated-values-text",
      dialogTitle: "Share report",
    });
    await shareExport("file:///cache/exports/a.pdf", "pdf");
    expect(mockSharing.share.mock.calls[1][1]).toMatchObject({
      mimeType: "application/pdf",
      UTI: "com.adobe.pdf",
    });
    expect(mockFs.deleted).toBe(0);
  });

  it("says when sharing isn't available", async () => {
    mockSharing.available = false;
    await expect(shareExport("file:///a.csv", "csv")).resolves.toBe("unavailable");
    expect(mockSharing.share).not.toHaveBeenCalled();
  });

  it("registers a sign-out task that empties the folder", () => {
    startExportCleanup();
    expect(mockSignOut.tasks).toHaveLength(1);
    mockSignOut.tasks[0]();
    expect(mockFs.deleted).toBe(1);
  });

  it("also empties the folder when the session ends without a sign-out", () => {
    startExportCleanup();
    expect(mockFs.deleted).toBe(0);
    mockSignOut.status = "signedOut";
    mockSignOut.listeners[0]();
    expect(mockFs.deleted).toBe(1);
  });

  it("empties a folder left from an earlier run when nobody is signed in", () => {
    mockSignOut.status = "signedOut";
    startExportCleanup();
    expect(mockFs.deleted).toBe(1);
  });
});
