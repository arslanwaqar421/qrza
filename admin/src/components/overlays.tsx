"use client";

import { usePathname } from "next/navigation";
import { useEffect, useSyncExternalStore, type FormEvent } from "react";

import { Modal } from "@/components/modal";
import { NOTHING_SHOWN, readOverlays, subscribeOverlays, type Asked } from "@/lib/client/dialogs";

/** Shows what lib/client/dialogs.ts asks and says. Mounted once, in the root layout. */
export function Overlays() {
  const { asked, toast } = useSyncExternalStore(subscribeOverlays, readOverlays, () => NOTHING_SHOWN);
  const pathname = usePathname();

  // A question belongs to the page it was asked on: going Back answers it with no.
  useEffect(() => () => readOverlays().asked?.answer(null), [pathname]);

  return (
    <>
      {asked && <QuestionDialog key={asked.id} asked={asked} />}
      {/* Always there, so screen readers notice the text arriving. */}
      <div className="toast" role="status">
        {toast && <p key={toast.id}>{toast.text}</p>}
      </div>
    </>
  );
}

function QuestionDialog({ asked: { question, answer } }: { asked: Asked }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    answer(String(new FormData(event.currentTarget).get("note") ?? ""));
  }
  return (
    <Modal title={question.title} onClose={() => answer(null)}>
      <form onSubmit={submit} className="stack">
        {question.text && <p>{question.text}</p>}
        {"note" in question && (
          <label>
            {question.note.label}
            <input name="note" maxLength={question.note.maxLength} autoComplete="off" />
          </label>
        )}
        <div className="end-row">
          <button type="button" className="secondary" onClick={() => answer(null)}>
            {question.dismiss ?? "Cancel"}
          </button>
          <button type="submit" className={question.stop ? "danger" : undefined}>
            {question.action}
          </button>
        </div>
      </form>
    </Modal>
  );
}
