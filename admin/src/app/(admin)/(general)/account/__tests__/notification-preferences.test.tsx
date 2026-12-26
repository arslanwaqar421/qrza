// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";

import { NotificationPreferences } from "../notification-preferences";

const PATH = "/api/bff/me/notification-preferences";

afterEach(cleanup);

function row(category: string, push = true, email = false, mandatory = false, in_app = true) {
  return { category, mandatory, channels: { in_app, push, email } };
}

const ITEMS = [
  row("expense_added"),
  row("comment", false, false, false, false),
  row("security", true, true, true),
  row("brand_new_thing"),
];

const getItems = () => Response.json({ items: ITEMS });

function box(name: string): HTMLInputElement {
  return screen.getByRole<HTMLInputElement>("checkbox", { name });
}

function saveButton(): HTMLButtonElement {
  return screen.getByRole<HTMLButtonElement>("button", { name: /Sav(e notifications|ing…)/ });
}

/** The body the PUT should carry for ITEMS with expense email turned on. */
const SENT = {
  items: ITEMS.map(({ category, channels }) => ({
    category,
    channels: category === "expense_added" ? { ...channels, email: true } : channels,
  })),
};

const SAVED = { items: ITEMS.map((item) => (item.category === "expense_added" ? row("expense_added", true, true) : item)) };

describe("notification preferences", () => {
  it("shows the loaded values under plain-language names, in the API's order", async () => {
    stubFetch({ [`GET ${PATH}`]: getItems });
    render(<NotificationPreferences />);
    await screen.findByRole("table");
    expect(screen.getAllByRole("rowheader").map((cell) => cell.textContent)).toEqual([
      "Expense added",
      "Comments",
      "Security · Always on",
      "Brand new thing",
    ]);
    expect(box("Expense added, push").checked).toBe(true);
    expect(box("Expense added, email").checked).toBe(false);
    expect(box("Comments, push").checked).toBe(false);
  });

  it("keeps mandatory categories checked and disabled", async () => {
    stubFetch({ [`GET ${PATH}`]: getItems });
    render(<NotificationPreferences />);
    await screen.findByRole("table");
    for (const name of ["Security, push", "Security, email"]) {
      expect(box(name).checked).toBe(true);
      expect(box(name).disabled).toBe(true);
    }
  });

  it("sends the whole matrix with only the changed value, then says it saved", async () => {
    const calls = stubFetch({ [`GET ${PATH}`]: getItems, [`PUT ${PATH}`]: () => Response.json(SAVED) });
    render(<NotificationPreferences />);
    await screen.findByRole("table");
    const user = userEvent.setup();
    await user.click(box("Expense added, email"));
    await user.click(saveButton());
    expect((await screen.findByRole("status")).textContent).toBe("Saved.");
    // Includes the unknown and mandatory categories and in_app as loaded, without ``mandatory``.
    expect(calls.find((c) => c.key === `PUT ${PATH}`)?.body).toStrictEqual(SENT);
    expect(box("Expense added, email").checked).toBe(true);
    expect(saveButton().disabled).toBe(true);
    await user.click(box("Expense added, push"));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("is disabled with nothing to save, and a double click sends one request", async () => {
    let answer: (response: Response) => void = () => {};
    const calls = stubFetch({
      [`GET ${PATH}`]: getItems,
      [`PUT ${PATH}`]: () => new Promise<Response>((resolve) => (answer = resolve)),
    });
    render(<NotificationPreferences />);
    await screen.findByRole("table");
    expect(saveButton().disabled).toBe(true);
    const user = userEvent.setup();
    await user.click(box("Expense added, email"));
    await user.click(box("Expense added, email"));
    expect(saveButton().disabled).toBe(true);
    await user.click(box("Expense added, email"));
    await user.dblClick(saveButton());
    expect(saveButton().disabled).toBe(true);
    expect(box("Expense added, push").disabled).toBe(true);
    expect(calls.filter((c) => c.key === `PUT ${PATH}`)).toHaveLength(1);
    answer(Response.json(SAVED));
    expect(await screen.findByText("Saved.")).toBeTruthy();
  });

  it("keeps the choices after a failed save and can save again", async () => {
    let attempts = 0;
    stubFetch({
      [`GET ${PATH}`]: getItems,
      [`PUT ${PATH}`]: () =>
        ++attempts === 1 ? Response.json({ code: "service_unavailable" }, { status: 503 }) : Response.json(SAVED),
    });
    render(<NotificationPreferences />);
    await screen.findByRole("table");
    const user = userEvent.setup();
    await user.click(box("Expense added, email"));
    await user.click(saveButton());
    expect((await screen.findByRole("alert")).textContent).toBe("The service is busy. Try again shortly.");
    expect(box("Expense added, email").checked).toBe(true);
    await user.click(saveButton());
    expect(await screen.findByText("Saved.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("can retry a failed load", async () => {
    let attempts = 0;
    stubFetch({
      [`GET ${PATH}`]: () =>
        ++attempts === 1 ? Response.json({ code: "service_unavailable" }, { status: 503 }) : getItems(),
    });
    render(<NotificationPreferences />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("checkbox")).toBeNull();
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
