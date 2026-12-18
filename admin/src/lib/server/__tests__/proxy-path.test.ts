import { describe, expect, it } from "vitest";

import { toApiPath } from "../proxy-path";

describe("toApiPath", () => {
  it("joins plain segments", () => {
    expect(toApiPath(["workspaces", "0b8f-1c", "members"])).toBe("/workspaces/0b8f-1c/members");
  });

  it.each([
    [[]],
    [[".."]],
    [["workspaces", ".."]],
    [["workspaces", "a/b"]],
    [["workspaces", "a%2Fb"]],
    [["workspaces", "a b"]],
    [["workspaces", ""]],
    [["auth", "login"]],
    [["auth"]],
    [Array.from({ length: 13 }, () => "a")],
    [["x".repeat(65)]],
  ])("refuses %j", (segments) => {
    expect(toApiPath(segments)).toBeNull();
  });
});
