import type { Group, SharedGroup } from "../types";

import { WORKSPACE_ID } from "./fixtures";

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

/** A group the signed-in person is a guest of. */
export function sharedGroup(overrides: Partial<SharedGroup> = {}): SharedGroup {
  return {
    workspace_id: WORKSPACE_ID,
    workspace_name: "Ayesha's personal workspace",
    workspace_status: "active",
    currency: "PKR",
    settlement_policy: "recipient_confirmation",
    group_id: GROUP_ID,
    group_name: "Hunza trip",
    group_status: "active",
    shared_by: "Ayesha",
    joined_at: "2026-12-18T00:00:00Z",
    net: "-1500.00",
    ...overrides,
  };
}
