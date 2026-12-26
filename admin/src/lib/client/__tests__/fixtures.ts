import type { Workspace } from "../types";

export const WORKSPACE_ID = "6f1c2b9e-1d4a-4c39-9d8e-2a6b5c4d3e21";

export function workspace(overrides: Partial<Workspace> = {}): Workspace {
  return {
    id: WORKSPACE_ID,
    type: "organization",
    name: "Flat 4",
    description: null,
    base_currency: "PKR",
    settlement_policy: "automatic",
    oversight_enabled: false,
    status: "active",
    archived_at: null,
    version: 1,
    created_at: "2026-12-18T00:00:00Z",
    updated_at: "2026-12-18T00:00:00Z",
    role: "owner",
    currency_locked: false,
    ...overrides,
  };
}

type Route = (init: RequestInit) => Response | Promise<Response>;

/** Stub fetch with handlers keyed on "METHOD /url"; anything else is a 404. */
export function stubFetch(routes: Record<string, Route>) {
  const calls: { key: string; body: unknown }[] = [];
  const fetchMock = async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${String(input)}`;
    calls.push({ key, body: typeof init.body === "string" ? JSON.parse(init.body) : undefined });
    const route = routes[key];
    return route ? route(init) : Response.json({ code: "not_found" }, { status: 404 });
  };
  globalThis.fetch = fetchMock as typeof fetch;
  return calls;
}
