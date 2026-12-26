"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { ErrorText } from "@/components/error-text";
import { Icon } from "@/components/icon";
import { Loading, PageLoading } from "@/components/loading";
import { PageHead } from "@/components/page-head";
import { Picture } from "@/components/picture";
import { isUuid } from "@/lib/client/ids";
import { ROLE_LABEL } from "@/lib/client/labels";
import { readWorkspace, type WorkspaceEntry } from "@/lib/client/shared-groups";
import { useRead } from "@/lib/client/use-load";
import { useWaiting, WaitingProvider, waitingText } from "@/lib/client/waiting";
import { useWorkspace, WorkspaceContext } from "@/lib/client/workspace";

import { SharedGroupLinks } from "../../(general)/shared-with-you";
import { Shell, SideNav } from "../../shell";
import { OwnershipOfferNotice } from "./ownership";
import { workspaceTabs } from "./tabs";

/** The open section: the page itself, or the section a deeper page belongs to. */
function currentTab(pathname: string, base: string, path: string): "page" | "true" | undefined {
  if (pathname === `${base}${path}`) return "page";
  return path !== "" && pathname.startsWith(`${base}${path}/`) ? "true" : undefined;
}

export default function WorkspaceLayout({ children }: { children: ReactNode }) {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const pathname = usePathname();
  const valid = isUuid(workspaceId);
  const { load, reload } = useRead<WorkspaceEntry>(valid ? `/workspaces/${workspaceId}` : null, null, readWorkspace);

  if (!valid) {
    return (
      <Shell>
        <p className="fail">That workspace doesn&apos;t exist.</p>
      </Shell>
    );
  }
  if (load.state !== "ready") {
    return (
      <Shell nav={load.state === "loading" ? <Loading lines={6} /> : undefined}>
        {load.state === "loading" ? <PageLoading /> : <ErrorText error={load.error} />}
      </Shell>
    );
  }

  const { workspace, shared } = load.data;
  const base = `/workspaces/${workspace.id}`;
  if (shared !== null) {
    // A guest has the group's pages and their own debts' pages, and nothing else here.
    const theirs = [`${base}/groups/`, `${base}/debts/`].some((prefix) => pathname.startsWith(prefix));
    return (
      <WorkspaceContext.Provider value={{ workspace, reload }}>
        <Shell>
          {theirs ? (
            children
          ) : (
            <>
              <PageHead
                title={workspace.name}
                sub="You're a guest here, so you see only what is shared with you."
              />
              <SharedGroupLinks groups={shared} />
            </>
          )}
        </Shell>
      </WorkspaceContext.Provider>
    );
  }
  return (
    <WorkspaceContext.Provider value={{ workspace, reload }}>
      <WaitingProvider>
        <Shell top={<Switcher />} nav={<WorkspaceNav />}>
          <OwnershipOfferNotice />
          {children}
        </Shell>
      </WaitingProvider>
    </WorkspaceContext.Provider>
  );
}

/** Which workspace this is; it leads to the others. */
function Switcher() {
  const { workspace } = useWorkspace();
  const archived = workspace.status === "archived";
  return (
    <Link href="/" className="switcher" aria-label={`${workspace.name}. Switch workspace`}>
      <Picture name={workspace.name} id={workspace.logo_id} kind="workspace" size={2.4} />
      <span className="grow">
        <span>{workspace.name}</span>
        <span className="sub">
          {ROLE_LABEL[workspace.role]}
          {archived && " · archived"}
        </span>
      </span>
      <Icon name="switch" size={20} />
    </Link>
  );
}

function WorkspaceNav() {
  const { workspace } = useWorkspace();
  const pathname = usePathname();
  const waiting = waitingText(useWaiting());
  const base = `/workspaces/${workspace.id}`;
  return (
    <SideNav
      label="Workspace"
      items={workspaceTabs(workspace).map((tab) => ({
        href: `${base}${tab.path}`,
        label: tab.label,
        icon: tab.icon,
        gap: tab.gap,
        current: currentTab(pathname, base, tab.path),
        ...(tab.path === "" && { count: waiting, waiting: `${waiting} waiting for you` }),
      }))}
    />
  );
}
