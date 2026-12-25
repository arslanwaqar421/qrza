import Link from "next/link";
import type { ReactNode } from "react";

import { Icon } from "@/components/icon";

/** The way back to the page this one belongs to. */
export function BackLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link href={href} className="back">
      <Icon name="back" size={20} />
      {children}
    </Link>
  );
}

/** A page's heading, what it is about in a few words, and the main thing to do on it. */
export function PageHead({
  title,
  sub,
  children,
}: {
  title: ReactNode;
  sub?: ReactNode;
  /** The main action, at the end of the line. */
  children?: ReactNode;
}) {
  return (
    <header className="head">
      <div className="grow">
        <h1>{title}</h1>
        {sub && <p className="sub">{sub}</p>}
      </div>
      {children}
    </header>
  );
}
