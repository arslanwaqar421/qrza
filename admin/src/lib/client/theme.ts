"use client";

import { useSyncExternalStore } from "react";

import { THEME_COOKIE, type Theme } from "@/lib/theme";

const DARK = "(prefers-color-scheme: dark)";
const YEAR_SECONDS = 31_536_000;
const listeners = new Set<() => void>();

function systemTheme(): Theme {
  return window.matchMedia?.(DARK).matches ? "dark" : "light";
}

function shownTheme(): Theme {
  const chosen = document.documentElement.dataset.theme;
  return chosen === "light" || chosen === "dark" ? chosen : systemTheme();
}

function subscribe(listener: () => void): () => void {
  const system = window.matchMedia?.(DARK);
  listeners.add(listener);
  system?.addEventListener("change", listener);
  return () => {
    listeners.delete(listener);
    system?.removeEventListener("change", listener);
  };
}

/**
 * Show the site light or dark from now on, in this browser. Choosing what the
 * system already uses goes back to following the system. The choice is a cookie,
 * so the server sends the next page in the right colours at once.
 */
export function chooseTheme(theme: Theme): void {
  const follow = theme === systemTheme();
  if (follow) delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  document.cookie = `${THEME_COOKIE}=${follow ? "" : theme}; path=/; max-age=${follow ? 0 : YEAR_SECONDS}; samesite=lax`;
  listeners.forEach((listener) => listener());
}

/** The colours on screen now: the person's choice, or the system's setting. */
export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, shownTheme, () => "light");
}
