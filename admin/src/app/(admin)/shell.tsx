"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";

import { Icon, type IconName } from "@/components/icon";
import { Picture } from "@/components/picture";
import { VerifyEmailBanner } from "@/components/verify-email-banner";
import { describeError, signOut } from "@/lib/client/api";
import { leaveTo } from "@/lib/client/leave";
import { unreadText, useUnread } from "@/lib/client/notifications";
import { useAccount } from "@/lib/client/session";
import { showCurrent } from "@/lib/client/show-current";
import { chooseTheme, useTheme } from "@/lib/client/theme";

/** Where a menu's link leads from the page open now: that page itself, or one that this page belongs to. */
type Current = "page" | "true" | undefined;

export interface NavItem {
  href: string;
  label: string;
  icon: IconName;
  current: Current;
  /** Sets it a little apart from the item above. */
  gap?: boolean;
  /** Things waiting there; ``waiting`` says it in words. */
  count?: string | null;
  waiting?: string;
}

/**
 * The frame of every signed-in page: the menu at the side (on top on a phone)
 * and the page beside it. ``top`` and ``nav`` are the workspace's own; without
 * them the menu leads to the list of workspaces.
 */
export function Shell({ top, nav, children }: { top?: ReactNode; nav?: ReactNode; children: ReactNode }) {
  const pathname = usePathname();
  return (
    <div className="app">
      <div className="side">
        {top ?? (
          <Link href="/" className="switcher">
            <span className="mark" aria-hidden="true">
              Q
            </span>
            <span className="grow">
              <span>QRZA Admin</span>
            </span>
          </Link>
        )}
        {nav ?? (
          <SideNav
            label="Main"
            items={[
              { href: "/", label: "Workspaces", icon: "home", current: pathname === "/" ? "page" : undefined },
            ]}
          />
        )}
        <SideFoot />
      </div>
      <main className="main">
        <div className="page">
          <VerifyEmailBanner />
          {children}
        </div>
      </main>
    </div>
  );
}

/** Links with a mark behind the open one, which slides when another is opened. */
export function SideNav({ label, items }: { label: string; items: NavItem[] }) {
  const at = items.findIndex((item) => item.current);
  const nav = useRef<HTMLElement>(null);
  const current = items[at]?.href;
  // On a phone the menu is one scrolling row: keep the open section in view.
  useLayoutEffect(() => showCurrent(nav.current), [current]);
  const gaps = items.slice(0, at + 1).filter((item) => item.gap).length;
  return (
    <nav ref={nav} className="nav" aria-label={label}>
      {at >= 0 && <span className="pill" aria-hidden="true" style={{ "--at": at, "--gaps": gaps } as CSSProperties} />}
      {items.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          className={item.gap ? "gap" : undefined}
          aria-current={item.current}
          aria-label={item.count ? `${item.label}, ${item.waiting}` : undefined}
        >
          <Icon name={item.icon} />
          {item.label}
          {item.count && (
            <span className="badge" aria-hidden="true">
              {item.count}
            </span>
          )}
        </Link>
      ))}
    </nav>
  );
}

/** What is the same everywhere: notifications, colours, the account and signing out. */
export function SideFoot() {
  const account = useAccount();
  const pathname = usePathname();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSignOut() {
    setBusy(true);
    setError(null);
    try {
      await signOut();
    } catch (caught) {
      setError(`Sign-out failed. ${describeError(caught)}`);
      setBusy(false);
      return;
    }
    leaveTo("/sign-in");
  }

  return (
    <div className="foot">
      {error && (
        <p role="alert" className="fail">
          {error}
        </p>
      )}
      <NotificationsLink current={pathname === "/notifications"} />
      <ThemeSwitch />
      <Link href="/account" title="Your account" aria-current={pathname === "/account" ? "page" : undefined}>
        <Picture name={account.display_name} id={account.avatar_id} kind="person" size={1.625} />
        <span className="label">{account.display_name}</span>
      </Link>
      <button type="button" title="Sign out" onClick={handleSignOut} disabled={busy}>
        <Icon name="out" />
        <span className="label">Sign out</span>
      </button>
    </div>
  );
}

/** The inbox link, with the unread count when there is one. */
function NotificationsLink({ current }: { current: boolean }) {
  const { load } = useUnread();
  const unread = unreadText(load.state === "ready" ? load.data : undefined);
  return (
    <Link
      href="/notifications"
      title="Notifications"
      aria-current={current ? "page" : undefined}
      aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
    >
      <Icon name="bell" />
      <span className="label">Notifications</span>
      {unread && (
        <span className="badge" aria-hidden="true">
          {unread}
        </span>
      )}
    </Link>
  );
}

function ThemeSwitch() {
  const other = useTheme() === "dark" ? "light" : "dark";
  const label = other === "dark" ? "Dark mode" : "Light mode";
  return (
    <button type="button" title={label} onClick={() => chooseTheme(other)}>
      <Icon name={other === "dark" ? "moon" : "sun"} />
      <span className="label">{label}</span>
    </button>
  );
}
