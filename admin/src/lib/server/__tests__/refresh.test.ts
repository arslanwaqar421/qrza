import { beforeEach, describe, expect, it, vi } from "vitest";

import { refreshOnce, resetRefreshState } from "../refresh";
import { PAIR } from "./helpers";

describe("refreshOnce", () => {
  beforeEach(() => resetRefreshState());

  it("exchanges a token once for parallel callers", async () => {
    let release!: () => void;
    const exchange = vi.fn(
      () =>
        new Promise<{ ok: true; pair: typeof PAIR }>((resolve) => {
          release = () => resolve({ ok: true, pair: PAIR });
        }),
    );
    const first = refreshOnce("old", exchange);
    const second = refreshOnce("old", exchange);
    release();
    expect(await first).toEqual({ ok: true, pair: PAIR });
    expect(await second).toEqual({ ok: true, pair: PAIR });
    expect(exchange).toHaveBeenCalledTimes(1);
  });

  it("answers a late caller from the brief memory, then forgets", async () => {
    let now = 1_000;
    const exchange = vi.fn(async () => ({ ok: true as const, pair: PAIR }));
    await refreshOnce("old", exchange, () => now);
    now += 29_000;
    await refreshOnce("old", exchange, () => now);
    expect(exchange).toHaveBeenCalledTimes(1);
    now += 2_000;
    await refreshOnce("old", exchange, () => now);
    expect(exchange).toHaveBeenCalledTimes(2);
  });

  it("treats a thrown exchange as a failed refresh", async () => {
    const result = await refreshOnce("old", async () => {
      throw new Error("network");
    });
    expect(result).toEqual({ ok: false });
  });

  it("keeps different tokens apart", async () => {
    const exchange = vi.fn(async () => ({ ok: true as const, pair: PAIR }));
    await refreshOnce("a", exchange);
    await refreshOnce("b", exchange);
    expect(exchange).toHaveBeenCalledTimes(2);
  });
});
