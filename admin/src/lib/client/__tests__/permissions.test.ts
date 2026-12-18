import { describe, expect, it } from "vitest";

import { canArchiveWorkspace, canEditWorkspace } from "../permissions";
import { workspace } from "./fixtures";

describe("workspace permissions", () => {
  it.each([
    ["owner", true, true],
    ["admin", true, false],
    ["member", false, false],
    ["viewer", false, false],
  ] as const)("%s edits=%s archives=%s", (role, edits, archives) => {
    expect(canEditWorkspace(workspace({ role }))).toBe(edits);
    expect(canArchiveWorkspace(workspace({ role }))).toBe(archives);
  });

  it("offers nothing in an archived workspace", () => {
    const archived = workspace({ status: "archived" });
    expect(canEditWorkspace(archived)).toBe(false);
    expect(canArchiveWorkspace(archived)).toBe(false);
  });
});
