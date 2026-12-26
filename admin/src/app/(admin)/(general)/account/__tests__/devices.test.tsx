// @vitest-environment jsdom
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "@/lib/client/__tests__/fixtures";
import { setSignedOutHandler, type DeviceSession } from "@/lib/client/api";
import { dialogs } from "@/lib/client/dialogs";

import { Devices } from "../devices";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  setSignedOutHandler(() => {});
});

const LIST = "GET /api/session/devices";
const REMOVE = "DELETE /api/session/devices/s2";

const MAC_CHROME =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36";

function session(overrides: Partial<DeviceSession> = {}): DeviceSession {
  return {
    id: "s1",
    device_name: null,
    platform: null,
    user_agent: MAC_CHROME,
    ip_address: "203.0.113.7",
    city: null,
    country: null,
    created_at: "2026-12-01T10:00:00Z",
    last_used_at: "2026-12-20T10:00:00Z",
    current: true,
    ...overrides,
  };
}

const PHONE = session({ id: "s2", device_name: "Ayesha's phone", current: false });
const items = (...list: DeviceSession[]) => () => Response.json({ items: list });
const signOutPhone = () => screen.findByRole("button", { name: "Sign out Ayesha's phone" });

describe("signed-in devices", () => {
  it("labels sessions in the API's order", async () => {
    const agents = [
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36 Edg/140.0",
      "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
      "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
      "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Mobile Safari/537.36",
      "QRZA/1 CFNetwork/1568 Darwin/24.0.0",
      "okhttp/4.12.0",
      "curl/8.0",
      null,
    ];
    stubFetch({
      [LIST]: items(
        PHONE,
        session(),
        ...agents.map((user_agent, i) => session({ id: `a${i}`, user_agent, current: false })),
      ),
    });
    render(<Devices />);
    expect(screen.getByRole("status", { name: "Loading" })).toBeTruthy();
    const rows = await screen.findAllByRole("listitem");
    expect(rows.map((row) => row.querySelector("strong")?.textContent)).toEqual([
      "Ayesha's phone",
      "Chrome on macOS",
      "Edge on Windows",
      "Safari on iOS",
      "Firefox on Linux",
      "Chrome on Android",
      "QRZA app on iPhone or iPad",
      "QRZA app on Android",
      "Unknown device",
      "Unknown device",
    ]);
    expect(rows[0].textContent).toMatch(/Signed in 2026-12-01 \d\d:\d\d · Last used 2026-12-20 \d\d:\d\d/);
    expect(document.body.textContent).not.toContain("203.0.113.7");
  });

  it("shows the place each device was last used in, and credits DB-IP", async () => {
    stubFetch({
      [LIST]: items(
        session({ city: "Lahore", country: "Pakistan" }),
        session({ id: "s3", city: "Singapore", current: false }),
        session({ id: "s4", country: "Pakistan", current: false }),
        PHONE,
      ),
    });
    render(<Devices />);
    const rows = await screen.findAllByRole("listitem");
    expect(rows[0].textContent).toContain("Near Lahore, Pakistan");
    expect(rows[1].textContent).toMatch(/Near SingaporeSigned in/);
    expect(rows[2].textContent).toContain("In Pakistan");
    expect(rows[3].textContent).not.toMatch(/Near|In /);
    const credit = screen.getByRole("link", { name: "IP Geolocation by DB-IP" });
    expect(credit.getAttribute("href")).toBe("https://db-ip.com");
    expect(screen.getByText(/Places are estimated/)).toBeTruthy();
  });

  it("says nothing about places when none is known", async () => {
    stubFetch({ [LIST]: items(session(), PHONE) });
    render(<Devices />);
    await screen.findAllByRole("listitem");
    expect(screen.queryByText(/Near|estimated/)).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("marks this browser, without a button, and says there are no others", async () => {
    stubFetch({ [LIST]: items(session()) });
    render(<Devices />);
    const row = await screen.findByRole("listitem");
    expect(row.textContent).toContain("This browser");
    expect(within(row).queryByRole("button")).toBeNull();
    expect(screen.getByText("No other signed-in devices.")).toBeTruthy();
  });

  it("signs out after confirmation and reloads", async () => {
    const confirm = vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let signedOut = false;
    stubFetch({
      [LIST]: () => Response.json({ items: signedOut ? [session()] : [session(), PHONE] }),
      [REMOVE]: () => {
        signedOut = true;
        return new Response(null, { status: 204 });
      },
    });
    render(<Devices />);
    await userEvent.setup().click(await signOutPhone());
    expect(await screen.findByText("No other signed-in devices.")).toBeTruthy();
    expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ title: "Sign out Ayesha's phone?" }));
  });

  it("sends nothing when the confirmation is cancelled", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(false);
    const calls = stubFetch({ [LIST]: items(session(), PHONE) });
    render(<Devices />);
    await userEvent.setup().click(await signOutPhone());
    expect(calls.map((c) => c.key)).toEqual([LIST]);
  });

  it("sends one request for a double click", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({ [LIST]: items(session(), PHONE), [REMOVE]: () => new Promise<Response>(() => {}) });
    render(<Devices />);
    const button = await signOutPhone();
    await userEvent.setup().dblClick(button);
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(calls.filter((c) => c.key === REMOVE)).toHaveLength(1);
  });

  it("reloads without an error when the session is already gone", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    let gone = false;
    stubFetch({
      [LIST]: () => Response.json({ items: gone ? [session()] : [session(), PHONE] }),
      [REMOVE]: () => {
        gone = true;
        return Response.json({ code: "session_not_found" }, { status: 404 });
      },
    });
    render(<Devices />);
    await userEvent.setup().click(await signOutPhone());
    expect(await screen.findByText("No other signed-in devices.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows any other failure and keeps the list", async () => {
    vi.spyOn(dialogs, "confirm").mockResolvedValue(true);
    const calls = stubFetch({
      [LIST]: items(session(), PHONE),
      [REMOVE]: () => Response.json({ code: "api_unreachable" }, { status: 502 }),
    });
    render(<Devices />);
    const button = await signOutPhone();
    await userEvent.setup().click(button);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect((button as HTMLButtonElement).disabled).toBe(false);
    expect(calls.filter((c) => c.key === LIST)).toHaveLength(1);
  });

  it("can retry a failed load", async () => {
    let fail = true;
    stubFetch({
      [LIST]: () =>
        fail ? Response.json({ code: "api_unreachable" }, { status: 502 }) : Response.json({ items: [session()] }),
    });
    render(<Devices />);
    const retry = await screen.findByRole("button", { name: "Try again" });
    expect(screen.getByRole("alert")).toBeTruthy();
    fail = false;
    await userEvent.setup().click(retry);
    expect(await screen.findByRole("listitem")).toBeTruthy();
  });

  it("sends the user to sign in on a 401", async () => {
    const signedOut = vi.fn();
    setSignedOutHandler(signedOut);
    stubFetch({ [LIST]: () => Response.json({ code: "unauthenticated" }, { status: 401 }) });
    render(<Devices />);
    await waitFor(() => expect(signedOut).toHaveBeenCalled());
  });
});
