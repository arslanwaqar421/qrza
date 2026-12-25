"use client";

import { useRef, useState } from "react";

import { ACCEPT_ATTRIBUTE, fileUrl, formatSize } from "@/lib/client/files";
import type { Attachment } from "@/lib/client/types";

/** One thumbnail. A file that is quarantined or not ready answers an error, so a placeholder shows. */
function Thumbnail({ src, label }: { src: string; label: string }) {
  const [broken, setBroken] = useState(false);
  if (broken) {
    return (
      <span className="muted" role="img" aria-label={`${label} is not available`}>
        Not available (still being checked, or blocked)
      </span>
    );
  }
  return (
    <a href={src} target="_blank" rel="noopener noreferrer">
      {/* eslint-disable-next-line @next/next/no-img-element -- served by our own route, not optimisable */}
      <img
        src={src}
        alt={label}
        loading="lazy"
        width={96}
        height={96}
        className="thumb"
        onError={() => setBroken(true)}
      />
    </a>
  );
}

/**
 * The files attached to a record, as thumbnails with their size and who
 * attached them. A thumbnail opens the full image in a new tab, through the
 * same /api/files route. ``canRemove`` decides per file whether Remove shows.
 */
export function AttachmentList({
  workspaceId,
  attachments,
  oversight,
  nameOf,
  canRemove,
  onRemove,
  busy = false,
  noun = "Receipt",
}: {
  /** What a file is called in labels: "Receipt" or "Proof". */
  noun?: string;
  workspaceId: string;
  attachments: readonly Attachment[];
  oversight: boolean;
  nameOf: (userId: string) => string;
  canRemove?: (attachment: Attachment) => boolean;
  onRemove?: (attachment: Attachment) => void;
  busy?: boolean;
}) {
  if (attachments.length === 0) return <p className="muted">None yet.</p>;
  return (
    <ul className="list">
      {attachments.map((attachment, index) => {
        const label = `${noun} ${index + 1}`;
        return (
          <li key={attachment.file_id} className="line">
            <Thumbnail src={fileUrl(workspaceId, attachment.file_id, oversight)} label={label} />
            <span className="grow">
              <span className="title">{label}</span>
              <span className="sub">
                {formatSize(attachment.size_bytes)}, added by {nameOf(attachment.attached_by)}
              </span>
            </span>
            {onRemove && canRemove?.(attachment) && (
              <button
                type="button"
                className="link"
                disabled={busy}
                aria-label={`Remove ${label.toLowerCase()}`}
                onClick={() => onRemove(attachment)}
              >
                Remove
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** A button that opens the file picker and hands the chosen file on. */
export function UploadButton({
  label,
  onFile,
  busy = false,
}: {
  label: string;
  onFile: (file: File) => void;
  busy?: boolean;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <button type="button" className="secondary" disabled={busy} onClick={() => input.current?.click()}>
        {busy ? "Uploading…" : label}
      </button>
      <input
        ref={input}
        type="file"
        accept={ACCEPT_ATTRIBUTE}
        hidden
        aria-label={label}
        data-testid="receipt-input"
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          // Reset so choosing the same file again still fires a change.
          event.currentTarget.value = "";
          if (file) onFile(file);
        }}
      />
    </>
  );
}
