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
  });

  it("asks for 10 to 128 characters in a new password, counting emoji as one", () => {
    expect(newPasswordError("123456789")).toBeDefined();
    expect(newPasswordError("1234567890")).toBeUndefined();
    expect(newPasswordError("x".repeat(129))).toBeDefined();
    expect(newPasswordError("🙂".repeat(10))).toBeUndefined();
  });

  it("checks display names", () => {
    expect(displayNameError("  ")).toBe("Enter your name.");
    expect(displayNameError("a\u0007b")).toBeDefined();
    expect(displayNameError("x".repeat(61))).toBeDefined();
    expect(displayNameError("Ayesha")).toBeUndefined();
  });
});
