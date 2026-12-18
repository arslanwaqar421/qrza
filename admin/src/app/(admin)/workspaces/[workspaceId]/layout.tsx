"use client";

import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { ErrorText } from "@/components/error-text";
import type { Workspace } from "@/lib/client/types";
import { useLoad } from "@/lib/client/use-load";
import { WorkspaceContext } from "@/lib/client/workspace";

import { workspaceTabs } from "./tabs";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export default function WorkspaceLayout({ children }: { children: ReactNode }) {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const pathname = usePathname();
  const valid = UUID.test(workspaceId);
  const { load, reload } = useLoad<Workspace>(valid ? `/workspaces/${workspaceId}` : null);

  if (!valid) return <p className="fail">That workspace doesn&apos;t exist.</p>;
  if (load.state === "loading") return <p className="muted">Loading…</p>;
  if (load.state === "failed") return <ErrorText error={load.error} />;

  const workspace = load.data;
  const base = `/workspaces/${workspace.id}`;
  return (
    <WorkspaceContext.Provider value={{ workspace, reload }}>
      <div className="stack">
        <p>
          <Link href="/">All workspaces</Link>
        </p>
        <h1>
          {workspace.name}
          {workspace.status === "archived" && <span className="muted"> (archived)</span>}
        </h1>
        <nav className="tabs" aria-label="Workspace">
          {workspaceTabs(workspace).map((tab) => {
            const href = `${base}${tab.path}`;
            return (
              <Link key={tab.path} href={href} aria-current={pathname === href ? "page" : undefined}>
                {tab.label}
              </Link>
            );
          })}
        </nav>
        {children}
      </div>
    </WorkspaceContext.Provider>
  );
}
