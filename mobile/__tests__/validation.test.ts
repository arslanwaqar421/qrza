import {
  displayNameError,
  emailError,
  newPasswordError,
  normaliseEmail,
} from "../src/auth/validation";

describe("validation", () => {
  it("normalises emails like the API", () => {
    expect(normaliseEmail("  A@B.Example ")).toBe("a@b.example");
  });

  it("accepts plain emails and refuses odd ones", () => {
    expect(emailError("a@b.co")).toBeUndefined();
    expect(emailError("")).toBe("Enter your email.");
    expect(emailError("no-at-sign")).toBeDefined();
    expect(emailError("a@localhost")).toBeDefined();
    expect(emailError("a b@c.com")).toBeDefined();
    expect(emailError("a\u200c@b.co")).toBeDefined();
    expect(emailError("a\u200f@b.co")).toBeDefined();
    expect(emailError("a\u00ad@b.co")).toBeDefined();
  });

  it("asks for 10 to 128 characters in a new password, counting emoji as one", () => {
    expect(newPasswordError("123456789")).toBeDefined();
    expect(newPasswordError("1234567890")).toBeUndefined();
    expect(newPasswordError("x".repeat(129))).toBeDefined();
    expect(newPasswordError("🙂".repeat(10))).toBeUndefined();
  });

  it("counts a new password after NFKC normalisation, like the API", () => {
    // Each ligature becomes "ff": 70 typed, 140 counted.
    expect(newPasswordError("\ufb00".repeat(70))).toBe("Use at most 128 characters.");
    // e + combining acute composes to one character.
    expect(newPasswordError("e\u0301".repeat(10))).toBeUndefined();
    expect(newPasswordError("e\u0301".repeat(5))).toBe("Use at least 10 characters.");
  });

  it("checks display names", () => {
    expect(displayNameError("  ")).toBe("Enter your name.");
    expect(displayNameError("a\u0007b")).toBe("Remove hidden or control characters.");
    expect(displayNameError("a\u200cb")).toBe("Remove hidden or control characters.");
    expect(displayNameError("a\u200fb")).toBe("Remove hidden or control characters.");
    expect(displayNameError("a\u00adb")).toBe("Remove hidden or control characters.");
    expect(displayNameError("x".repeat(61))).toBeDefined();
    expect(displayNameError("Ayesha")).toBeUndefined();
  });
});
