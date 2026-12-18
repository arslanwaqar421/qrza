import type { Group } from "../types";

export const GROUP_ID = "0d3a6c1e-8a51-4f7d-9c62-1b2e3f4a5b6c";

export function group(overrides: Partial<Group> = {}): Group {
  return {
    id: GROUP_ID,
    name: "Hunza trip",
    description: null,
    status: "active",
    created_by: "me",
    archived_at: null,
    version: 1,
    created_at: "2026-12-18T00:00:00Z",
    updated_at: "2026-12-18T00:00:00Z",
    is_manager: true,
    ...overrides,
  };
}
