// @vitest-environment jsdom
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useLoad } from "../use-load";
import { stubFetch } from "./fixtures";

describe("useLoad", () => {
  it("shows loading, not the old data, when the path changes", async () => {
    stubFetch({
      "GET /api/bff/a": () => Response.json({ name: "a" }),
      "GET /api/bff/b": () => Response.json({ name: "b" }),
    });
    const { result, rerender } = renderHook(({ path }) => useLoad<{ name: string }>(path), {
      initialProps: { path: "/a" },
    });
    await waitFor(() => expect(result.current.load).toEqual({ state: "ready", data: { name: "a" } }));
    rerender({ path: "/b" });
    expect(result.current.load).toEqual({ state: "loading" });
    await waitFor(() => expect(result.current.load).toEqual({ state: "ready", data: { name: "b" } }));
  });

  it("counts each answer, a reload's too", async () => {
    stubFetch({ "GET /api/bff/a": () => Response.json({ name: "a" }) });
    const { result } = renderHook(() => useLoad<{ name: string }>("/a"));
    expect(result.current.answers).toBe(0);
    await waitFor(() => expect(result.current.answers).toBe(1));
    act(() => result.current.reload());
    await waitFor(() => expect(result.current.answers).toBe(2));
    expect(result.current.load).toEqual({ state: "ready", data: { name: "a" } });
  });
});
