import { localDateTime } from "@/lib/client/audit";
import { timeAgo } from "@/lib/client/dates";

/** When something happened, in words while it is recent. The exact time shows on hover. */
export function When({ at }: { at: string }) {
  return (
    <time dateTime={at} title={localDateTime(at)}>
      {timeAgo(at)}
    </time>
  );
}
