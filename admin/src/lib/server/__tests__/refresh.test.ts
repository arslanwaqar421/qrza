import { beforeEach, describe, expect, it, vi } from "vitest";

import { TIMEOUT_MS } from "../backend";
import { REMEMBER_MS, refreshOnce, RefreshUnavailableError, resetRefreshState } from "../refresh";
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

  it("remembers a new pair for longer than an API call can take", () => {
    // A request whose refresh succeeded but whose API call then timed out must
    // not leave the browser holding a token that is no longer remembered.
    expect(REMEMBER_MS).toBeGreaterThan(TIMEOUT_MS);
  });

  it("answers a late caller from the brief memory, then forgets", async () => {
    let now = 1_000;
    const exchange = vi.fn(async () => ({ ok: true as const, pair: PAIR }));
    await refreshOnce("old", exchange, () => now);
    now += REMEMBER_MS - 1_000;
    await refreshOnce("old", exchange, () => now);
    expect(exchange).toHaveBeenCalledTimes(1);
    now += 2_000;
    await refreshOnce("old", exchange, () => now);
    expect(exchange).toHaveBeenCalledTimes(2);
  });

  it("does not remember a refused refresh", async () => {
    const exchange = vi.fn(async () => ({ ok: false as const }));
    expect(await refreshOnce("old", exchange)).toEqual({ ok: false });
    await refreshOnce("old", exchange);
    expect(exchange).toHaveBeenCalledTimes(2);
  });

  it("passes an unavailable refresh to every waiting caller and does not remember it", async () => {
    let fail!: () => void;
    const exchange = vi.fn(
      () =>
        new Promise<{ ok: true; pair: typeof PAIR }>((_, reject) => {
          fail = () => reject(new RefreshUnavailableError("5"));
        }),
    );
    const first = refreshOnce("old", exchange);
    const second = refreshOnce("old", exchange);
    fail();
    await expect(first).rejects.toBeInstanceOf(RefreshUnavailableError);
    await expect(second).rejects.toBeInstanceOf(RefreshUnavailableError);
    const retried = vi.fn(async () => ({ ok: true as const, pair: PAIR }));
    expect(await refreshOnce("old", retried)).toEqual({ ok: true, pair: PAIR });
    expect(exchange).toHaveBeenCalledTimes(1);
  });

  it("keeps different tokens apart", async () => {
    const exchange = vi.fn(async () => ({ ok: true as const, pair: PAIR }));
    await refreshOnce("a", exchange);
    await refreshOnce("b", exchange);
    expect(exchange).toHaveBeenCalledTimes(2);
  });
});
