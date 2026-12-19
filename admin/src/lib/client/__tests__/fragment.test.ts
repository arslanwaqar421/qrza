// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";

import { takeFragmentToken } from "../fragment";

afterEach(() => window.history.replaceState(null, "", "/"));

describe("takeFragmentToken", () => {
  it("returns the token and removes the fragment from the address", () => {
    window.history.replaceState(null, "", "/verify-email#token=abc_DEF-123");
    expect(takeFragmentToken()).toBe("abc_DEF-123");
    expect(window.location.href).toBe("http://localhost:3000/verify-email");
    expect(window.location.hash).toBe("");
  });

  it("keeps the query string but drops the fragment", () => {
    window.history.replaceState(null, "", "/reset-password?from=mail#token=abc");
    expect(takeFragmentToken()).toBe("abc");
    expect(window.location.pathname + window.location.search + window.location.hash).toBe(
      "/reset-password?from=mail",
    );
  });

  it("returns null when there is no fragment", () => {
    window.history.replaceState(null, "", "/verify-email");
    expect(takeFragmentToken()).toBeNull();
  });

  it.each(["#token=a%20b", "#token=<script>", "#other=abc", "#token="])(
    "refuses %s and still clears the fragment",
    (hash) => {
      window.history.replaceState(null, "", `/verify-email${hash}`);
      expect(takeFragmentToken()).toBeNull();
      expect(window.location.hash).toBe("");
    },
  );
});
