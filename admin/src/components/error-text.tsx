import { describeError } from "@/lib/client/api";

/** A load or save error, in plain words. */
export function ErrorText({ error }: { error: unknown }) {
  return (
    <p role="alert" className="fail">
      {describeError(error)}
    </p>
  );
}
