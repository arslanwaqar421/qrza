import { describe, expect, it, vi } from "vitest";

import nextConfig from "../../../../next.config";
import { proxy, config as proxyConfig } from "../../../proxy";
import { generateNonce, pageContentSecurityPolicy, STATIC_CONTENT_SECURITY_POLICY } from "../csp";
import { request } from "./helpers";

function directive(policy: string, name: string): string {
  const found = policy
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(`${name} `));
  if (!found) throw new Error(`no ${name} in ${policy}`);
  return found;
}

describe("content security policy", () => {
  it("gives production pages a nonce and strict-dynamic, with no unsafe-inline or unsafe-eval scripts", () => {
    const scripts = directive(pageContentSecurityPolicy("abc123==", false), "script-src");
    expect(scripts).toBe("script-src 'self' 'nonce-abc123==' 'strict-dynamic'");
    expect(scripts).not.toContain("unsafe-inline");
    expect(scripts).not.toContain("unsafe-eval");
  });

  it("adds unsafe-eval in development only, still without unsafe-inline", () => {
    const scripts = directive(pageContentSecurityPolicy("abc123==", true), "script-src");
    expect(scripts).toContain("'unsafe-eval'");
    expect(scripts).not.toContain("unsafe-inline");
  });

  it("keeps framing, plugins and base-uri locked down", () => {
    const policy = pageContentSecurityPolicy("abc123==", false);
    expect(policy).toContain("frame-ancestors 'none'");
    expect(policy).toContain("object-src 'none'");
    expect(policy).toContain("base-uri 'self'");
  });

  it("refuses a nonce that could break out of the header", () => {
    expect(() => pageContentSecurityPolicy("x'; script-src *", false)).toThrow();
    expect(() => pageContentSecurityPolicy("", false)).toThrow();
  });

  it("makes a fresh 128-bit base64 nonce each time", () => {
    const first = generateNonce();
    const second = generateNonce();
    expect(first).toMatch(/^[A-Za-z0-9+/]{22}==$/);
    expect(first).not.toBe(second);
  });

  it("allows no inline script at all on non-page responses", () => {
    const scripts = directive(STATIC_CONTENT_SECURITY_POLICY, "script-src");
    expect(scripts).toBe("script-src 'self'");
  });

  it("sends the static policy, without unsafe-inline scripts, from next.config", async () => {
    const rules = await nextConfig.headers!();
    const csp = rules[0].headers.find((h) => h.key === "Content-Security-Policy");
    expect(csp?.value).toBe(STATIC_CONTENT_SECURITY_POLICY);
    expect(directive(csp!.value, "script-src")).not.toContain("unsafe-inline");
  });
});

describe("proxy", () => {
  it("sets the same per-request nonce policy on the response and on the request Next.js renders", () => {
    vi.stubEnv("NODE_ENV", "production");
    const response = proxy(request("/sign-in"));
    const policy = response.headers.get("content-security-policy");
    expect(directive(policy!, "script-src")).toMatch(/^script-src 'self' 'nonce-[A-Za-z0-9+/]{22}==' 'strict-dynamic'$/);
    // NextResponse.next({ request: { headers } }) forwards overridden request headers this way.
    expect(response.headers.get("x-middleware-request-content-security-policy")).toBe(policy);
  });

  it("uses a different nonce for every request", () => {
    const first = proxy(request("/")).headers.get("content-security-policy");
    const second = proxy(request("/")).headers.get("content-security-policy");
    expect(first).not.toBe(second);
  });

  it("skips API routes and build assets", () => {
    const source = proxyConfig.matcher[0].source;
    const pattern = new RegExp(`^${source}$`);
    expect(pattern.test("/sign-in")).toBe(true);
    expect(pattern.test("/")).toBe(true);
    expect(pattern.test("/workspaces/abc")).toBe(true);
    expect(pattern.test("/api/bff/me")).toBe(false);
    expect(pattern.test("/_next/static/chunks/a.js")).toBe(false);
    expect(pattern.test("/favicon.ico")).toBe(false);
  });
});

describe("proxy on a prefetch", () => {
  it("replaces a policy the client sent, so a page nonce never comes from the request", () => {
    const response = proxy(
      request("/sign-in", {
        headers: { purpose: "prefetch", "content-security-policy": "script-src 'nonce-attacker'" },
      }),
    );
    const forwarded = response.headers.get("x-middleware-request-content-security-policy");
    expect(forwarded).not.toContain("attacker");
    expect(forwarded).toBe(response.headers.get("content-security-policy"));
    expect(proxyConfig.matcher[0]).not.toHaveProperty("missing");
  });
});
