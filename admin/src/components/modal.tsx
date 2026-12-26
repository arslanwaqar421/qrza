"use client";

import { useId, useLayoutEffect, useRef, type ReactNode } from "react";

/**
 * A dialog over the page, open for as long as it is mounted. The browser keeps
 * focus inside it, closes it on Escape and gives focus back afterwards.
 */
export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();

  useLayoutEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    // Also when Next.js hides the page with this dialog on it (it keeps pages mounted).
    return () => element?.close();
  }, []);

  return (
    <dialog
      ref={dialog}
      aria-labelledby={heading}
      // The event comes a moment after closing: by then React may have shown it again.
      onClose={(event) => {
        if (event.target === dialog.current && !dialog.current.open) onClose();
      }}
    >
      <div className="stack">
        <h2 id={heading}>{title}</h2>
        {children}
      </div>
    </dialog>
  );
}
