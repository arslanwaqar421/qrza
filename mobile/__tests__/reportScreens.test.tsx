import { router } from "expo-router";
import { act, fireEvent, renderRouter, screen } from "expo-router/testing-library";

import { ApiError } from "../src/api/errors";
import type { RequestOptions } from "../src/api/http";
import type { GroupReport, PersonalReport } from "../src/api/reports";

type Handler = (path: string, options: RequestOptions) => unknown;

const mockApi = { handler: (() => undefined) as Handler };
const mockState = {
  status: "signedIn" as const,
  user: {
    id: "u1",
    email: "ayesha@example.com",
    display_name: "Ayesha",
    email_verified_at: null,
    last_active_workspace_id: null,
    onboarding_completed_at: "2026-12-18T00:00:00Z",
  },
};
const mockSession = {
  getState: () => mockState,
  subscribe: () => () => {},
  onSignOut: () => () => {},
  restore: jest.fn(async () => {}),
  refreshUser: jest.fn(async () => {}),
  updateUser: jest.fn(),
  authorized: jest.fn(async (path: string, options: RequestOptions = {}) =>
    mockApi.handler(path, options),
  ),
};
jest.mock("../src/auth/session", () => ({
  get session() {
    return mockSession;
  },
}));

const personal: PersonalReport = {
  from: "2025-12-24",
  to: "2026-12-24",
  currency: "PKR",
  totals: { paid: "1500.00", share: "1000.00", net: "500.00" },
  by_month: [{ month: "2026-12", paid: "1500.00", share: "1000.00", net: "500.00" }],
  by_category: [
    { category: { id: "c1", name: null }, paid: "1500.00", share: "1000.00", net: "500.00" },
  ],
  settled: { paid: "0.00", received: "200.00" },
  outstanding: { owed_to_me: "0.00", i_owe: "75.00", net: "-75.00" },
};

const group: GroupReport = {
  from: "2025-12-24",
  to: "2026-12-24",
  currency: "PKR",
  group_id: "g1",
  totals: { expense_count: 2, amount: "900.00" },
  by_month: [{ month: "2026-12", expense_count: 2, amount: "900.00" }],
  by_category: [{ category: { id: "c1", name: "Food" }, expense_count: 2, amount: "900.00" }],
  people: [
    { person: { id: "u1", display_name: "Ayesha" }, paid: "900.00", share: "450.00", net: "450.00" },
    { person: { id: "u2", display_name: null }, paid: "0.00", share: "450.00", net: "-450.00" },
  ],
};

const PERSONAL = "/workspaces/w1/reports/personal";
const GROUP = "/workspaces/w1/reports/groups/g1";

function serve(handler: (path: string, options: RequestOptions) => unknown) {
  mockApi.handler = (path, options) => {
    const answer = handler(path, options);
    if (answer !== undefined) return answer;
    throw new Error(`unexpected GET ${path}`);
  };
}

const open = (url: string) => renderRouter("src/app", { initialUrl: url });
const reportCalls = () =>
  mockSession.authorized.mock.calls.filter(([path]) => path.includes("/reports/"));

afterEach(() => mockSession.authorized.mockClear());

describe("personal report", () => {
  it("shows totals, breakdowns, payments and what is open now", async () => {
    serve((path) => (path === PERSONAL ? personal : undefined));
    await open("/workspaces/w1/reports");
    expect(await screen.findByText("24 Dec 2025 to 24 Dec 2026")).toBeTruthy();
    expect(screen.getByText("Dec 2026")).toBeTruthy();
    expect(screen.getByText("Uncategorised")).toBeTruthy();
    expect(screen.getAllByText("Paid PKR 500.00 more than your share").length).toBe(3);
    expect(
      screen.getByLabelText(
        "Dec 2026: you paid PKR 1,500.00, your share was PKR 1,000.00. Paid PKR 500.00 more than your share.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByLabelText("You received PKR 200.00 in payments completed in this period."),
    ).toBeTruthy();
    expect(screen.getByText("This is today's balance, not the period's.")).toBeTruthy();
    expect(screen.getByText("You owe PKR 75.00")).toBeTruthy();
    expect(reportCalls()[0][1]?.query).toEqual({});
  });

  it("says a period is empty, keeping payments and what is open", async () => {
    serve((path) =>
      path === PERSONAL
        ? {
            ...personal,
            totals: { paid: "0.00", share: "0.00", net: "0.00" },
            by_month: [],
            by_category: [],
          }
        : undefined,
    );
    await open("/workspaces/w1/reports");
    expect(await screen.findByText("No expenses in this period.")).toBeTruthy();
    expect(screen.queryByText("By month")).toBeNull();
    expect(screen.getByText("Payments completed in this period")).toBeTruthy();
    expect(screen.getByText("Open now")).toBeTruthy();
  });

  it("sends custom dates only when applied and valid", async () => {
    serve((path) => (path === PERSONAL ? personal : undefined));
    await open("/workspaces/w1/reports");
    await screen.findByText("Dec 2026");
    await fireEvent.press(screen.getByRole("radio", { name: "Custom" }));
    expect(screen.queryByText("Dec 2026")).toBeNull();
    await fireEvent.changeText(screen.getByLabelText("From (YYYY-MM-DD)"), "2026-02-02");
    await fireEvent.changeText(screen.getByLabelText("To (YYYY-MM-DD)"), "2026-02-01");
    expect(reportCalls()).toHaveLength(1);
    await fireEvent.press(screen.getByRole("button", { name: "Apply" }));
    expect(screen.getByText("The end date can't be before the start date.")).toBeTruthy();
    expect(reportCalls()).toHaveLength(1);
    await fireEvent.changeText(screen.getByLabelText("To (YYYY-MM-DD)"), "2026-03-01");
    await fireEvent.press(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("Dec 2026")).toBeTruthy();
    expect(reportCalls()[1][1]?.query).toEqual({ from: "2026-02-02", to: "2026-03-01" });
  });

  it("drops the old period's figures when the new one fails to load", async () => {
    serve((path, options) => {
      if (path !== PERSONAL) return undefined;
      if (options.query?.from) throw new ApiError(503, "report_timeout", null);
      return personal;
    });
    await open("/workspaces/w1/reports");
    await screen.findByText("Dec 2026");
    await fireEvent.press(screen.getByRole("radio", { name: "This month" }));
    expect(
      await screen.findByText("The report took too long. Try a shorter period."),
    ).toBeTruthy();
    expect(screen.queryByText("Dec 2026")).toBeNull();
    expect(screen.queryByText("24 Dec 2025 to 24 Dec 2026")).toBeNull();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

describe("group report", () => {
  it("shows totals, breakdowns and each person", async () => {
    serve((path) => (path === GROUP ? group : undefined));
    await open("/workspaces/w1/groups/g1/report");
    expect(await screen.findByText("Total spent")).toBeTruthy();
    expect(screen.getByText("Food")).toBeTruthy();
    expect(screen.getAllByLabelText(/: PKR 900.00 spent in 2 expenses\.$/)).toHaveLength(2);
    expect(screen.getByText("You")).toBeTruthy();
    expect(
      screen.getByLabelText(
        "Former participant: paid PKR 0.00, their share was PKR 450.00. Paid PKR 450.00 less than their share.",
      ),
    ).toBeTruthy();
    expect(reportCalls()[0][1]?.query).toEqual({});
  });

  it("says a period is empty", async () => {
    serve((path) =>
      path === GROUP
        ? {
            ...group,
            totals: { expense_count: 0, amount: "0.00" },
            by_month: [],
            by_category: [],
            people: [],
          }
        : undefined,
    );
    await open("/workspaces/w1/groups/g1/report");
    expect(await screen.findByText("No expenses in this period.")).toBeTruthy();
    expect(screen.queryByText("By person")).toBeNull();
  });

  it("explains a group that can't be found", async () => {
    serve((path) => {
      if (path === GROUP) throw new ApiError(404, "not_found", null);
      return undefined;
    });
    await open("/workspaces/w1/groups/g1/report");
    expect(await screen.findByText(/We couldn't find that/)).toBeTruthy();
  });
});

// ---- Exports ----

const mockFiles = {
  download: jest.fn(async (..._args: unknown[]) => "file:///cache/exports/f.csv"),
  share: jest.fn(async (..._args: unknown[]) => "shared" as "shared" | "unavailable"),
};
jest.mock("../src/exports/exportFile", () => ({
  exportFileName: (scope: string, from: string, to: string, format: string) =>
    `qrza-report-${scope}-${from}-${to}.${format}`,
  downloadExport: (...args: unknown[]) => mockFiles.download(...args),
  shareExport: (...args: unknown[]) => mockFiles.share(...args),
  startExportCleanup: () => () => {},
}));

const EXPORTS = "/workspaces/w1/exports";
type Reply = { status: string; error_code?: string | null; download_url?: string | null };
const exportState = (reply: Reply) => ({
  id: "e1",
  scope: "personal",
  format: "csv",
  status: reply.status,
  created_at: "2026-12-24T00:00:00Z",
  finished_at: null,
  error_code: reply.error_code ?? null,
  download_url: reply.download_url ?? null,
  download_expires_at: null,
});

/** Serves the report, a created export and each status read in turn (the last repeats). */
function serveExports(reads: (Reply | Error)[], create: unknown = { export_id: "e1" }) {
  let read = 0;
  serve((path, options) => {
    if (path === PERSONAL) return personal;
    if (path === GROUP) return group;
    if (path === EXPORTS) {
      if (create instanceof Error) throw create;
      return create;
    }
    if (path === `${EXPORTS}/e1`) {
      const next = reads[Math.min(read, reads.length - 1)];
      read += 1;
      if (next instanceof Error) throw next;
      return exportState(next);
    }
    void options;
    return undefined;
  });
}
const postCalls = () =>
  mockSession.authorized.mock.calls.filter(([path, o]) => path === EXPORTS && o?.method === "POST");
const readCalls = () =>
  mockSession.authorized.mock.calls.filter(([path]) => path === `${EXPORTS}/e1`);
/** renderRouter turns on fake timers: move them on, with updates applied. */
const tick = (ms: number) =>
  act(async () => {
    await jest.advanceTimersByTimeAsync(ms);
  });

describe("exports", () => {
  beforeEach(() => {
    mockFiles.download.mockClear();
    mockFiles.share.mockReset();
    mockFiles.share.mockResolvedValue("shared");
  });

  async function exportCsv(url = "/workspaces/w1/reports") {
    await open(url);
    await screen.findByText("Export");
    await fireEvent.press(screen.getByRole("button", { name: "Export CSV" }));
  }

  it("goes from queued to ready to the share sheet, for the dates on screen", async () => {
    serveExports([
      { status: "queued" },
      { status: "running" },
      { status: "ready", download_url: "https://storage.example/f?sig=1" },
    ]);
    await exportCsv();
    expect(postCalls()[0][1]?.body).toEqual({
      scope: "personal",
      format: "csv",
      filters: { from: "2025-12-24", to: "2026-12-24" },
    });
    expect(await screen.findByText("Preparing your file…")).toBeTruthy();
    expect(readCalls()).toHaveLength(1);
    await tick(2000);
    expect(readCalls()).toHaveLength(2);
    expect(mockFiles.download).not.toHaveBeenCalled();
    await tick(2000);
    expect(readCalls()).toHaveLength(3);
    expect(mockFiles.download).toHaveBeenCalledWith(
      "https://storage.example/f?sig=1",
      "qrza-report-personal-2025-12-24-2026-12-24.csv",
    );
    expect(mockFiles.share).toHaveBeenCalledWith("file:///cache/exports/f.csv", "csv");
    expect(await screen.findByRole("button", { name: "Share again" })).toBeTruthy();
    await fireEvent.press(screen.getByRole("button", { name: "Share again" }));
    expect(mockFiles.share).toHaveBeenCalledTimes(2);
    expect(mockFiles.download).toHaveBeenCalledTimes(1);
  });

  it("sends the group for a group export, and one request for a double tap", async () => {
    serveExports([{ status: "queued" }]);
    await open("/workspaces/w1/groups/g1/report");
    await screen.findByText("Export");
    const button = screen.getByRole("button", { name: "Export PDF" });
    await fireEvent.press(button);
    await fireEvent.press(button);
    expect(postCalls()).toHaveLength(1);
    expect(postCalls()[0][1]?.body).toEqual({
      scope: "group",
      format: "pdf",
      filters: { group_id: "g1", from: "2025-12-24", to: "2026-12-24" },
    });
    expect(JSON.stringify(postCalls()[0][1])).not.toContain("oversight");
  });

  it("stops after 2 minutes, then checks the same export again", async () => {
    serveExports([{ status: "running" }]);
    await exportCsv();
    await tick(119_000);
    expect(screen.queryByText("This is taking longer than usual.")).toBeNull();
    await tick(2_000);
    expect(screen.getByText("This is taking longer than usual.")).toBeTruthy();
    const reads = readCalls().length;
    await tick(10_000);
    expect(readCalls()).toHaveLength(reads);
    await fireEvent.press(screen.getByRole("button", { name: "Check again" }));
    await tick(0);
    expect(readCalls().length).toBeGreaterThan(reads);
    expect(postCalls()).toHaveLength(1);
  });

  function failureCases(): [Reply, string][] {
    const cases: [Reply, string][] = [
      [{ status: "failed", error_code: "access_lost" }, "You can no longer open this report"],
      [{ status: "failed", error_code: "export_too_large" }, "Choose a shorter period"],
      [{ status: "failed", error_code: "report_timeout" }, "Choose a shorter period"],
      [{ status: "failed", error_code: "storage_unavailable" }, "couldn't be stored"],
      [{ status: "failed", error_code: "build_failed" }, "couldn't be built"],
      [{ status: "failed", error_code: "build_timed_out" }, "took too long to build"],
      [{ status: "failed", error_code: "mystery" }, "The export failed."],
      [{ status: "expired" }, "no longer available"],
    ];
    return cases;
  }

  it.each(failureCases())("explains a failed or expired export: %#", async (reply, text) => {
    serveExports([reply]);
    await exportCsv();
    expect(await screen.findByText(new RegExp(text))).toBeTruthy();
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeEnabled();
  });

  it("explains too many exports without hiding the report", async () => {
    serveExports([], new ApiError(429, "too_many_exports", null));
    await exportCsv();
    expect(await screen.findByText(/Wait for them to finish/)).toBeTruthy();
    expect(screen.getByText("Dec 2026")).toBeTruthy();
  });

  it("explains the hourly limit without hiding the report", async () => {
    serveExports([], new ApiError(429, "rate_limited", null));
    await exportCsv();
    expect(await screen.findByText(/hourly export limit/)).toBeTruthy();
    expect(screen.queryByText(/wait a minute/i)).toBeNull();
    expect(screen.getByText("Dec 2026")).toBeTruthy();
  });

  it("reads the export again for a new link when the download fails", async () => {
    serveExports([
      { status: "ready", download_url: "https://storage.example/old" },
      { status: "ready", download_url: "https://storage.example/new" },
    ]);
    mockFiles.download.mockRejectedValueOnce(new Error("boom"));
    await exportCsv();
    await tick(0);
    await fireEvent.press(await screen.findByRole("button", { name: "Try again" }));
    await tick(0);
    expect(mockFiles.download.mock.calls[1][0]).toBe("https://storage.example/new");
    expect(postCalls()).toHaveLength(1);
  });

  it("says when sharing isn't available", async () => {
    mockFiles.share.mockResolvedValue("unavailable");
    serveExports([{ status: "ready", download_url: "https://storage.example/f" }]);
    await exportCsv();
    await tick(0);
    expect(await screen.findByText("Sharing isn't available on this device.")).toBeTruthy();
  });

  it("stops reading when the screen is left, and carries on with the same export", async () => {
    serveExports([{ status: "running" }]);
    await exportCsv();
    await tick(0);
    await act(async () => {
      router.push("/workspaces/w1/groups/g1/report");
    });
    await screen.findByText("Total spent");
    const reads = readCalls().length;
    await tick(10_000);
    expect(readCalls()).toHaveLength(reads);
    await act(async () => {
      router.back();
    });
    await tick(0);
    expect(readCalls().length).toBeGreaterThan(reads);
    expect(postCalls()).toHaveLength(1);
    expect(mockFiles.share).not.toHaveBeenCalled();
  });
});
