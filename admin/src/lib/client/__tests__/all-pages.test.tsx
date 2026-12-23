// @vitest-environment jsdom
import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { useAllPages } from "../all-pages";
import { describeError, TooManyItemsError } from "../api";
import { stubFetch } from "./fixtures";

describe("useAllPages", () => {
  it("follows next_cursor, 100 at a time, keeping the path's query", async () => {
    const calls = stubFetch({
      "GET /api/bff/things?q=a&limit=100": () => Response.json({ data: [1, 2], next_cursor: "c 1" }),
      "GET /api/bff/things?q=a&limit=100&cursor=c%201": () => Response.json({ data: [3], next_cursor: null }),
    });
    const { result } = renderHook(() => useAllPages<number>("/things?q=a"));
    await waitFor(() => expect(result.current.load).toEqual({ state: "ready", data: [1, 2, 3] }));
    expect(calls).toHaveLength(2);
  });

  it("fails after 20 pages rather than return a list cut short", async () => {
    const calls = stubFetch({
      "GET /api/bff/things?limit=100": () => Response.json({ data: [1], next_cursor: "again" }),
      "GET /api/bff/things?limit=100&cursor=again": () => Response.json({ data: [1], next_cursor: "again" }),
    });
    const { result } = renderHook(() => useAllPages<number>("/things"));
    await waitFor(() => expect(result.current.load.state).toBe("failed"));
    expect(calls).toHaveLength(20);
    const load = result.current.load;
    expect(load.state === "failed" && load.error).toBeInstanceOf(TooManyItemsError);
    expect(describeError(new TooManyItemsError())).toBe("There are too many to list here (more than 2,000).");
  });
});
