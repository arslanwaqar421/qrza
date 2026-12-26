// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { parseTheme } from "@/lib/theme";

import { chooseTheme, useTheme } from "../theme";

let systemDark = false;

beforeEach(() => {
  systemDark = false;
  vi.stubGlobal("matchMedia", () => ({
    matches: systemDark,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
});

afterEach(() => {
  cleanup();
  delete document.documentElement.dataset.theme;
  document.cookie = "qrza-theme=; path=/; max-age=0";
});

describe("theme", () => {
  it("follows the system until someone chooses", () => {
    systemDark = true;
    const { result } = renderHook(() => useTheme());
    expect(result.current).toBe("dark");
  });

  it("keeps a choice in a cookie, for the server's next page", () => {
    const { result } = renderHook(() => useTheme());
    act(() => chooseTheme("dark"));
    expect(result.current).toBe("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.cookie).toContain("qrza-theme=dark");
  });

  it("goes back to following the system when its own colours are chosen", () => {
    const { result } = renderHook(() => useTheme());
    act(() => chooseTheme("dark"));
    act(() => chooseTheme("light"));
    expect(result.current).toBe("light");
    expect(document.documentElement.dataset.theme).toBeUndefined();
    expect(document.cookie).not.toContain("qrza-theme");
  });

  it("takes only the two themes from the cookie", () => {
    expect(parseTheme("dark")).toBe("dark");
    expect(parseTheme("light")).toBe("light");
    expect(parseTheme('dark" onload="x')).toBeFalsy();
    expect(parseTheme(undefined)).toBeFalsy();
  });
});
