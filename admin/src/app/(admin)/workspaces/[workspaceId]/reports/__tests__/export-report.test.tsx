// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ExportReport } from "@/components/export-report";
import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import type { PersonalReport, ReportExport } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import PersonalReportPage from "../page";

vi.mock("next/navigation", () => ({ usePathname: () => "" }));

const EXPORTS = `/api/bff/workspaces/${WORKSPACE_ID}/exports`;
const POST = `POST ${EXPORTS}`;
const READ = `GET ${EXPORTS}/e1`;
const URL_1 = "https://files.example/qrza.csv?sig=one";

/** The links followed, as the browser would get them. */
let followed: string[] = [];

beforeEach(() => {
  vi.useFakeTimers();
  followed = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    followed.push(this.href);
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function found(overrides: Partial<ReportExport> = {}): Response {
  return Response.json({ id: "e1", format: "csv", status: "queued", error_code: null, download_url: null, ...overrides });
}

const accepted = () => Response.json({ export_id: "e1" }, { status: 202 });
const ready = (url = URL_1) => found({ status: "ready", download_url: url });

/** Each call answers with the next of these; the last one repeats. */
function inTurn(...answers: (() => Response)[]) {
  let next = 0;
  return () => answers[Math.min(next++, answers.length - 1)]();
}

function renderExport(props: Partial<Parameters<typeof ExportReport>[0]> = {}) {
  return render(
    <WorkspaceContext.Provider value={{ workspace: workspace(), reload: vi.fn() }}>
      <ExportReport scope="personal" from="2026-01-01" to="2026-01-31" {...props} />
    </WorkspaceContext.Provider>,
  );
}

const pass = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;

async function press(name: string) {
  fireEvent.click(button(name));
  await pass();
}

const status = () => screen.getByRole("status").textContent;
const reads = (calls: { key: string }[]) => calls.filter((c) => c.key === READ).length;

describe("export request", () => {
  const PERIOD = { from: "2026-01-01", to: "2026-01-31" };

  it.each([
    ["Export CSV", { scope: "personal" }, { scope: "personal", format: "csv", filters: PERIOD }],
    ["Export PDF", { scope: "group", groupId: "g1" }, { scope: "group", format: "pdf", filters: { ...PERIOD, group_id: "g1" } }],
    [
      "Export CSV",
      { scope: "group", groupId: "g1", oversight: true },
      { scope: "group", format: "csv", filters: { ...PERIOD, group_id: "g1", oversight: true } },
    ],
    ["Export CSV", { scope: "workspace" }, { scope: "workspace", format: "csv", filters: PERIOD }],
    [
      "Export PDF",
      { scope: "workspace", oversight: true },
      { scope: "workspace", format: "pdf", filters: { ...PERIOD, oversight: true } },
    ],
  ] as const)("%s sends %o", async (name, props, body) => {
    const calls = stubFetch({ [POST]: accepted });
    renderExport(props);
    await press(name);
    expect(calls).toEqual([{ key: POST, body }]);
  });

  it("sends one request for a double click", async () => {
    const calls = stubFetch({ [POST]: accepted });
    renderExport();
    fireEvent.click(button("Export CSV"));
    fireEvent.click(button("Export CSV"));
    fireEvent.click(button("Export PDF"));
    await pass();
    expect(calls).toHaveLength(1);
    expect(button("Export PDF").disabled).toBe(true);
  });

  it("says to wait for other exports", async () => {
    stubFetch({ [POST]: () => Response.json({ code: "too_many_exports" }, { status: 429 }) });
    renderExport();
    await press("Export CSV");
    expect(screen.getByRole("alert").textContent).toContain("Wait for them to finish");
    expect(button("Export CSV").disabled).toBe(false);
  });

  it("says the hourly limit was reached", async () => {
    stubFetch({ [POST]: () => Response.json({ code: "rate_limited" }, { status: 429 }) });
    renderExport();
    await press("Export CSV");
    expect(screen.getByRole("alert").textContent).toBe("You've reached the hourly export limit. Try again later.");
  });
});

describe("waiting and downloading", () => {
  it("reads every 2 seconds until ready, then downloads with a new link each click", async () => {
    const calls = stubFetch({
      [POST]: accepted,
      [READ]: inTurn(
        () => found(),
        () => found({ status: "running" }),
        () => ready(),
        () => ready("https://files.example/qrza.csv?sig=two"),
        () => ready("http://files.example/qrza.csv?sig=three"),
      ),
    });
    renderExport();
    await press("Export CSV");
    expect(status()).toBe("Preparing your file…");
    await pass(1_999);
    expect(reads(calls)).toBe(0);
    await pass(1);
    expect(reads(calls)).toBe(1);
    await pass(4_000);
    expect(status()).toBe("Your CSV file is ready.");
    await pass(10_000);
    expect(reads(calls)).toBe(3);
    expect(followed).toEqual([]);

    await press("Download");
    await press("Download");
    expect(followed).toEqual(["https://files.example/qrza.csv?sig=two", "http://files.example/qrza.csv?sig=three"]);
    expect(document.body.innerHTML).not.toContain("files.example");
    expect(window.location.href).not.toContain("files.example");
  });

  it("follows only web links", async () => {
    stubFetch({ [POST]: accepted, [READ]: () => ready("javascript:alert(1)") });
    renderExport();
    await press("Export CSV");
    await pass(2_000);
    await press("Download");
    expect(followed).toEqual([]);
    expect(screen.getByRole("alert")).toBeTruthy();
  });

  it.each([
    ["access_lost", "can no longer read"],
    ["export_too_large", "shorter period"],
    ["report_timeout", "shorter period"],
    ["storage_unavailable", "couldn't be saved"],
    ["build_failed", "couldn't be built"],
    ["build_timed_out", "took too long"],
    ["something_new", "The export failed"],
  ])("puts %s into words and lets the person export again", async (code, words) => {
    stubFetch({ [POST]: accepted, [READ]: () => found({ status: "failed", error_code: code }) });
    renderExport();
    await press("Export CSV");
    await pass(2_000);
    expect(screen.getByRole("alert").textContent).toContain(words);
    expect(button("Export CSV").disabled).toBe(false);
  });

  it("says an expired file is gone", async () => {
    stubFetch({ [POST]: accepted, [READ]: () => found({ status: "expired" }) });
    renderExport();
    await press("Export CSV");
    await pass(2_000);
    expect(screen.getByRole("alert").textContent).toContain("no longer available");
    expect(button("Export CSV").disabled).toBe(false);
  });

  it.each([
    [() => found({ status: "expired" }), "no longer available"],
    [() => found({ status: "failed", error_code: "access_lost" }), "can no longer read"],
  ])("finds the export gone on Download", async (later, words) => {
    stubFetch({ [POST]: accepted, [READ]: inTurn(() => ready(), later) });
    renderExport();
    await press("Export CSV");
    await pass(2_000);
    await press("Download");
    expect(screen.getByRole("alert").textContent).toContain(words);
    expect(screen.queryByRole("button", { name: "Download" })).toBeNull();
    expect(followed).toEqual([]);
  });

  it("stops after 2 minutes; Check again reads the same export", async () => {
    let done = false;
    const calls = stubFetch({ [POST]: accepted, [READ]: () => (done ? ready() : found()) });
    renderExport();
    await press("Export CSV");
    await pass(120_000);
    expect(status()).toBe("Your file isn't ready yet.");
    const so_far = reads(calls);
    await pass(60_000);
    expect(reads(calls)).toBe(so_far);
    expect(button("Export CSV").disabled).toBe(true);

    done = true;
    await press("Check again");
    expect(status()).toBe("Your CSV file is ready.");
    expect(calls.filter((c) => c.key === POST)).toHaveLength(1);
  });

  it("shows a failed status read and offers Check again", async () => {
    const calls = stubFetch({
      [POST]: accepted,
      [READ]: inTurn(
        () => Response.json({ code: "service_unavailable" }, { status: 503 }),
        () => ready(),
      ),
    });
    renderExport();
    await press("Export CSV");
    await pass(2_000);
    expect(screen.getByRole("alert").textContent).toContain("busy");
    await pass(10_000);
    expect(reads(calls)).toBe(1);
    await press("Check again");
    expect(status()).toBe("Your CSV file is ready.");
    expect(calls.filter((c) => c.key === POST)).toHaveLength(1);
  });

  it("stops reading when the page is left", async () => {
    const calls = stubFetch({ [POST]: accepted, [READ]: () => found() });
    const { unmount } = renderExport();
    await press("Export CSV");
    await pass(2_000);
    unmount();
    await pass(10_000);
    expect(reads(calls)).toBe(1);
  });

  it("downloads nothing when the report is left while the link is read", async () => {
    stubFetch({ [POST]: accepted, [READ]: () => ready() });
    const { unmount } = renderExport();
    await press("Export CSV");
    await pass(2_000);
    fireEvent.click(button("Download"));
    unmount();
    await pass();
    expect(followed).toEqual([]);
  });
});

describe("on a report page", () => {
  const REPORT = `GET /api/bff/workspaces/${WORKSPACE_ID}/reports/personal`;

  function report(from: string): PersonalReport {
    const zero = { paid: "0.00", share: "0.00", net: "0.00" };
    return {
      from,
      to: "2026-12-24",
      currency: "PKR",
      totals: zero,
      by_month: [],
      by_category: [],
      settled: { paid: "0.00", received: "0.00" },
      outstanding: { owed_to_me: "0.00", i_owe: "0.00", net: "0.00" },
    };
  }

  it("uses the dates on screen and drops the export when the period changes", async () => {
    const calls = stubFetch({
      [REPORT]: () => Response.json(report("2025-12-25")),
      [`${REPORT}?from=2026-01-01`]: () => Response.json(report("2026-01-01")),
      [POST]: accepted,
      [READ]: () => found(),
    });
    render(
      <WorkspaceContext.Provider value={{ workspace: workspace(), reload: vi.fn() }}>
        <PersonalReportPage />
      </WorkspaceContext.Provider>,
    );
    expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
    await pass();
    await press("Export CSV");
    expect(calls.at(-1)?.body).toMatchObject({ filters: { from: "2025-12-25", to: "2026-12-24" } });

    await press("Choose dates");
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-01-01" } });
    await press("Apply");
    await pass(10_000);
    expect(reads(calls)).toBe(0);
    expect(status()).toBe("");
    expect(button("Export CSV").disabled).toBe(false);
  });
});
