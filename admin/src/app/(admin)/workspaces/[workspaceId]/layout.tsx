"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { ErrorText } from "@/components/error-text";
import { Named } from "@/components/picture";
import { isUuid } from "@/lib/client/ids";
import { readWorkspace, type WorkspaceEntry } from "@/lib/client/shared-groups";
import { useRead } from "@/lib/client/use-load";
import { WorkspaceContext } from "@/lib/client/workspace";

import { SharedGroupLinks } from "../../shared-with-you";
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

  if (!valid) return <p className="fail">That workspace doesn&apos;t exist.</p>;
  if (load.state === "loading") return <p className="muted">Loading…</p>;
  if (load.state === "failed") return <ErrorText error={load.error} />;

  const { workspace, shared } = load.data;
  const base = `/workspaces/${workspace.id}`;
  if (shared !== null) {
    // A guest has the group's pages and their own debts' pages, and nothing else here.
    const theirs = [`${base}/groups/`, `${base}/debts/`].some((prefix) => pathname.startsWith(prefix));
    return (
      <WorkspaceContext.Provider value={{ workspace, reload }}>
        <div className="stack">
          <p>
            <Link href="/">Home</Link>
          </p>
          {theirs ? (
            children
          ) : (
            <>
              <h1>{workspace.name}</h1>
              <p className="muted">You&apos;re a guest here, so you see only what is shared with you.</p>
              <SharedGroupLinks groups={shared} />
            </>
          )}
        </div>
      </WorkspaceContext.Provider>
    );
  }
  return (
    <WorkspaceContext.Provider value={{ workspace, reload }}>
      <div className="stack">
        <p>
          <Link href="/">All workspaces</Link>
        </p>
        <h1>
          <Named name={workspace.name} id={workspace.logo_id} kind="workspace" size={2.5}>
            {workspace.name}
            {workspace.status === "archived" && <span className="muted"> (archived)</span>}
          </Named>
        </h1>
        <nav className="tabs" aria-label="Workspace">
          {workspaceTabs(workspace).map((tab) => {
            const href = `${base}${tab.path}`;
            return (
              <Link key={tab.path} href={href} aria-current={currentTab(pathname, base, tab.path)}>
                {tab.label}
              </Link>
            );
          })}
        </nav>
        <OwnershipOfferNotice />
        {children}
      </div>
    </WorkspaceContext.Provider>
  );
}
