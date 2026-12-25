// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch, workspace, WORKSPACE_ID } from "@/lib/client/__tests__/fixtures";
import type { PersonalReport, Workspace, WorkspaceReport } from "@/lib/client/types";
import { WorkspaceContext } from "@/lib/client/workspace";

import { workspaceTabs } from "../../tabs";
import PersonalReportPage from "../page";
import WorkspaceReportPage from "../workspace/page";

vi.mock("next/navigation", () => ({ usePathname: () => "" }));

afterEach(cleanup);

const BASE = `GET /api/bff/workspaces/${WORKSPACE_ID}/reports`;
const PERIOD = { from: "2025-12-25", to: "2026-12-24", currency: "PKR" };

function personal(overrides: Partial<PersonalReport> = {}): PersonalReport {
  const value = { paid: "12345678901234567.89", share: "100.00", net: "12345678901234467.89" };
  return {
    ...PERIOD,
    totals: value,
    by_month: [{ month: "2026-12", ...value }],
    by_category: [{ category: { id: "c1", name: null }, paid: "10.00", share: "40.00", net: "-30.00" }],
    settled: { paid: "20.00", received: "30.00" },
    outstanding: { owed_to_me: "5.00", i_owe: "8.00", net: "-3.00" },
    ...overrides,
  };
}

function spending(overrides: Partial<WorkspaceReport> = {}): WorkspaceReport {
  const spent = { expense_count: 2, amount: "900.00" };
  return {
    ...PERIOD,
    totals: spent,
    by_month: [{ month: "2026-11", ...spent }],
    by_category: [{ category: { id: "c1", name: "Food" }, ...spent }],
    open_balances: "450.00",
    ...overrides,
  };
}

const EMPTY = { expense_count: 0, amount: "0.00" };

function renderPage(page: ReactNode, ws: Workspace = workspace()) {
  render(<WorkspaceContext.Provider value={{ workspace: ws, reload: vi.fn() }}>{page}</WorkspaceContext.Provider>);
}

function setDates(from: string, to: string) {
  if (!screen.queryByLabelText("From")) fireEvent.click(screen.getByRole("button", { name: "Choose dates" }));
  fireEvent.change(screen.getByLabelText("From"), { target: { value: from } });
  fireEvent.change(screen.getByLabelText("To"), { target: { value: to } });
}

describe("personal report", () => {
  it("shows totals, breakdowns, payments and what is open now", async () => {
    const calls = stubFetch({ [`${BASE}/personal`]: () => Response.json(personal()) });
    renderPage(<PersonalReportPage />);
    expect(await screen.findByText("Expenses dated 2025-12-25 to 2026-12-24.")).toBeTruthy();
    expect(screen.getByText("You paid PKR 12,345,678,901,234,467.89 more than your share")).toBeTruthy();
    const months = screen.getByRole("table", { name: "By month" });
    expect(within(months).getByRole("rowheader", { name: "Dec 2026" })).toBeTruthy();
    expect(within(months).getByRole("columnheader", { name: "Share" })).toBeTruthy();
    expect(within(months).getByText("PKR 12,345,678,901,234,567.89")).toBeTruthy();
    const categories = screen.getByRole("table", { name: "By category" });
    expect(within(categories).getByRole("rowheader", { name: "Uncategorised" })).toBeTruthy();
    expect(within(categories).getByText("PKR 30.00 less than share")).toBeTruthy();
    const open = screen.getByRole("region", { name: "Open now" });
    expect(within(open).getByText("You owe PKR 3.00")).toBeTruthy();
    expect(within(open).getByText("Today's balance, not the period's.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Workspace" }).getAttribute("href")).toBe(
      `/workspaces/${WORKSPACE_ID}/reports/workspace`,
    );
    expect(calls.map((c) => c.key)).toEqual([`${BASE}/personal`]);
  });

  it("says an empty period is empty, keeping payments and what is open", async () => {
    stubFetch({ [`${BASE}/personal`]: () => Response.json(personal({ by_month: [], by_category: [] })) });
    renderPage(<PersonalReportPage />, workspace({ role: "viewer", status: "archived" }));
    expect(await screen.findByText("No expenses of yours in this period.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("region", { name: "Payments completed in the period" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "Open now" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Workspace" })).toBeNull();
    expect(screen.queryByRole("link", { name: "My report" })).toBeNull();
  });

  it("sends dates only on Apply, checks them first, and 12 months sends none", async () => {
    const calls = stubFetch({
      [`${BASE}/personal`]: () => Response.json(personal()),
      [`${BASE}/personal?from=2026-01-01`]: () => Response.json(personal({ from: "2026-01-01" })),
    });
    renderPage(<PersonalReportPage />);
    await screen.findByRole("table", { name: "By month" });
    const user = userEvent.setup();

    setDates("2026-02-02", "2026-02-01");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    expect(screen.getByRole("alert").textContent).toContain("must not be before");
    setDates("2025-01-01", "2026-02-01");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    expect(screen.getByRole("alert").textContent).toContain("at most 366 days");
    setDates("2026-01-01", "");
    expect(calls).toHaveLength(1);

    await user.click(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("Expenses dated 2026-01-01 to 2026-12-24.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    await user.click(screen.getByRole("button", { name: "12 months" }));
    expect(await screen.findByText("Expenses dated 2025-12-25 to 2026-12-24.")).toBeTruthy();
    expect(calls.map((c) => c.key)).toEqual([`${BASE}/personal`, `${BASE}/personal?from=2026-01-01`, `${BASE}/personal`]);
  });

  it("reads from the first of the month for a usual period", async () => {
    vi.useFakeTimers({ now: new Date(2027, 0, 15), toFake: ["Date"] });
    const calls = stubFetch({
      [`${BASE}/personal`]: () => Response.json(personal()),
      [`${BASE}/personal?from=2026-11-01`]: () => Response.json(personal({ from: "2026-11-01" })),
    });
    renderPage(<PersonalReportPage />);
    const user = userEvent.setup();
    const chip = await screen.findByRole("button", { name: "3 months" });
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    await user.click(chip);
    expect(await screen.findByText("Expenses dated 2026-11-01 to 2026-12-24.")).toBeTruthy();
    expect(chip.getAttribute("aria-pressed")).toBe("true");
    expect(calls).toHaveLength(2);
    vi.useRealTimers();
  });

  it("drops the earlier figures when the new period fails to load", async () => {
    stubFetch({
      [`${BASE}/personal`]: () => Response.json(personal()),
      [`${BASE}/personal?to=2026-01-31`]: () => Response.json({ code: "report_timeout" }, { status: 503 }),
    });
    renderPage(<PersonalReportPage />);
    await screen.findByRole("table", { name: "By month" });
    setDates("", "2026-01-31");
    await userEvent.setup().click(screen.getByRole("button", { name: "Apply" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Try a shorter period");
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByText(/Expenses dated/)).toBeNull();
  });
});

describe("workspace report", () => {
  it("covers the caller's own groups by default", async () => {
    const calls = stubFetch({ [`${BASE}/workspace`]: () => Response.json(spending()) });
    renderPage(<WorkspaceReportPage />);
    const months = await screen.findByRole("table", { name: "By month" });
    expect(within(months).getByRole("rowheader", { name: "Nov 2026" })).toBeTruthy();
    expect(screen.getByRole("table", { name: "By category" })).toBeTruthy();
    expect(screen.getByText("Covers the groups you take part in.")).toBeTruthy();
    expect(screen.getByText("PKR 450.00")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(calls.map((c) => c.key)).toEqual([`${BASE}/workspace`]);
  });

  it("exports the workspace report, through oversight when read that way", async () => {
    const post = `POST /api/bff/workspaces/${WORKSPACE_ID}/exports`;
    const calls = stubFetch({
      [`${BASE}/workspace`]: () => Response.json(spending()),
      [`${BASE}/workspace?oversight=true`]: () => Response.json(spending({ open_balances: "999.00" })),
      [post]: () => Response.json({ export_id: "e1" }, { status: 202 }),
    });
    renderPage(<WorkspaceReportPage />, workspace({ oversight_enabled: true }));
    await screen.findByText("PKR 450.00");
    const user = userEvent.setup();
    await user.click(screen.getByRole("checkbox"));
    await screen.findByText("PKR 999.00");
    expect(screen.getByRole("button", { name: "Export PDF" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Export CSV" }));
    expect(calls.at(-1)).toEqual({
      key: post,
      body: { scope: "workspace", format: "csv", filters: { from: PERIOD.from, to: PERIOD.to, oversight: true } },
    });
  });

  it("keeps open balances when the period has no expenses", async () => {
    stubFetch({
      [`${BASE}/workspace`]: () => Response.json(spending({ totals: EMPTY, by_month: [], by_category: [] })),
    });
    renderPage(<WorkspaceReportPage />);
    expect(await screen.findByText("No expenses in this period.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByText("PKR 450.00")).toBeTruthy();
  });

  it("asks for oversight only while the box is ticked", async () => {
    const calls = stubFetch({
      [`${BASE}/workspace`]: () => Response.json(spending()),
      [`${BASE}/workspace?oversight=true`]: () => Response.json(spending({ open_balances: "999.00" })),
    });
    renderPage(<WorkspaceReportPage />, workspace({ role: "admin", oversight_enabled: true }));
    await screen.findByText("PKR 450.00");
    const box = screen.getByRole("checkbox", { name: "Include groups I'm not in" }) as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect(screen.getByText(/recorded in the audit log/)).toBeTruthy();
    const user = userEvent.setup();
    await user.click(box);
    expect(await screen.findByText("PKR 999.00")).toBeTruthy();
    await user.click(box);
    expect(await screen.findByText("PKR 450.00")).toBeTruthy();
    expect(calls.map((c) => c.key)).toEqual([`${BASE}/workspace`, `${BASE}/workspace?oversight=true`, `${BASE}/workspace`]);
  });

  it("explains when oversight has been turned off", async () => {
    stubFetch({
      [`${BASE}/workspace`]: () => Response.json(spending()),
      [`${BASE}/workspace?oversight=true`]: () => Response.json({ code: "oversight_disabled" }, { status: 403 }),
    });
    renderPage(<WorkspaceReportPage />, workspace({ oversight_enabled: true }));
    await screen.findByText("PKR 450.00");
    await userEvent.setup().click(screen.getByRole("checkbox"));
    expect(await screen.findByRole("heading", { name: "Oversight is off" })).toBeTruthy();
    expect(screen.queryByText("PKR 450.00")).toBeNull();
  });

  it("tells a Member it is not theirs without calling the API", () => {
    const calls = stubFetch({});
    renderPage(<WorkspaceReportPage />, workspace({ role: "member" }));
    expect(screen.getByText("Only the workspace Owner and Admins can read the workspace report.")).toBeTruthy();
    expect(calls).toEqual([]);
  });
});

describe("reports tab", () => {
  it("is there for every role, archived workspaces included", () => {
    for (const role of ["owner", "admin", "member", "viewer"] as const) {
      expect(workspaceTabs(workspace({ role, status: "archived" }))).toContainEqual(
        expect.objectContaining({ path: "/reports", label: "Reports" }),
      );
    }
  });
});
