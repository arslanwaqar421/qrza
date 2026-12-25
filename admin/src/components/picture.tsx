"use client";

import { useRef, useState } from "react";

import { ErrorText } from "@/components/error-text";
import { ACCEPT_ATTRIBUTE, pictureUrl, removePicture } from "@/lib/client/files";

/** "Ayesha Khan" → "AK"; one word gives one letter. */
export function initials(name: string | null | undefined): string {
  const words = (name ?? "").trim().split(/\s+/).filter(Boolean);
  const ends = words.length > 1 ? [words[0], words[words.length - 1]] : words;
  return ends.map((word) => [...word][0].toLocaleUpperCase()).join("") || "?";
}

interface PictureProps {
  name: string | null | undefined;
  /** The picture's id, or nothing to show initials. */
  id: string | null | undefined;
  /** People are round; workspaces and groups are square. */
  kind: "person" | "workspace" | "group";
  /** Width and height in rem. */
  size?: number;
}

/**
 * Someone's profile picture, or a workspace's or group's picture, with initials
 * when there is none or it can't be loaded. It always stands beside the name, so
 * screen readers skip it.
 */
export function Picture({ name, id, kind, size = 1.75 }: PictureProps) {
  const [broken, setBroken] = useState<string | null>(null);
  const shown = id && id !== broken;
  return (
    <span
      className={`picture ${kind}`}
      style={{ width: `${size}rem`, height: `${size}rem`, fontSize: `${size * 0.4}rem` }}
      aria-hidden="true"
    >
      {shown ? (
        // eslint-disable-next-line @next/next/no-img-element -- served by our own route, not optimisable
        <img src={pictureUrl(id)} alt="" loading="lazy" onError={() => setBroken(id)} />
      ) : (
        initials(name)
      )}
    </span>
  );
}

/** A picture and the name it belongs to, on one line. */
export function Named({ children, ...picture }: PictureProps & { children: React.ReactNode }) {
  return (
    <span className="named">
      <Picture {...picture} />
      <span>{children}</span>
    </span>
  );
}

/**
 * Shows a picture large, with buttons to choose another or remove it. It saves as
 * soon as a file is chosen. ``onSet`` uploads it; ``path`` is what DELETE removes.
 */
export function PictureEditor({
  noun,
  hint,
  path,
  onSet,
  onChanged,
  ...picture
}: Omit<PictureProps, "size"> & {
  /** What it is called in the buttons: "photo", "logo", "picture". */
  noun: string;
  hint?: string;
  path: string;
  onSet: (file: File) => Promise<string>;
  onChanged: (id: string | null) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"saving" | "removing" | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);

  async function run(kind: "saving" | "removing", change: () => Promise<string | null>) {
    setBusy(kind);
    setError(null);
    setDone(null);
    try {
      onChanged(await change());
      setDone(kind === "saving" ? "Saved." : "Removed.");
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="picture-editor">
      <Picture {...picture} size={5} />
      <div className="stack">
        <div className="row">
          <button type="button" className="secondary" disabled={busy !== null} onClick={() => input.current?.click()}>
            {busy === "saving" ? "Saving…" : picture.id ? `Change ${noun}` : `Add a ${noun}`}
          </button>
          {picture.id && (
            <button
              type="button"
              className="secondary"
              disabled={busy !== null}
              onClick={() => run("removing", () => removePicture(path).then(() => null))}
            >
              {busy === "removing" ? "Removing…" : `Remove ${noun}`}
            </button>
          )}
        </div>
        <input
          ref={input}
          type="file"
          accept={ACCEPT_ATTRIBUTE}
          hidden
          aria-label={`Choose a ${noun}`}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            // Reset so choosing the same file again still fires a change.
            event.currentTarget.value = "";
            if (file) void run("saving", () => onSet(file));
          }}
        />
        {hint && <p className="muted">{hint}</p>}
        {done && (
          <p role="status" className="ok">
            {done}
          </p>
        )}
        {error !== null && <ErrorText error={error} />}
      </div>
    </div>
  );
}
