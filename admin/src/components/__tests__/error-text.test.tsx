// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { ApiError } from "@/lib/client/api";

import { ErrorText } from "../error-text";

afterEach(cleanup);

describe("ErrorText", () => {
  it("shows the plain message alone when the API named no fields", () => {
    render(<ErrorText error={new ApiError(409, "version_conflict")} />);
    expect(screen.getByRole("alert").textContent).toBe(
      "Someone changed this since you opened it. Reload and try again.",
    );
    expect(screen.queryByRole("list")).toBeNull();
  });

  it("lists each field's message under the main one, as text", () => {
    render(
      <ErrorText
        error={
          new ApiError(422, "validation_failed", "Request validation failed", [
            { pointer: "/split/participants/0/percent", message: "percentages must add up to 100" },
            { pointer: "/title", message: "<b>required</b>" },
          ])
        }
      />,
    );
    const alert = screen.getByRole("alert");
    expect(within(alert).getByText("Some of the details aren't valid.")).toBeTruthy();
    const items = within(alert)
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(items).toEqual(["percentages must add up to 100", "<b>required</b>"]);
    expect(alert.querySelector("b")).toBeNull();
  });

  it("shows a generic message for anything that isn't an API error", () => {
    render(<ErrorText error={new Error("boom")} />);
    expect(screen.getByRole("alert").textContent).toBe("Something went wrong. Try again.");
  });
});
