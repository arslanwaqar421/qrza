/**
 * Questions and short messages shown over the page (components/overlays.tsx),
 * asked from anywhere: `if (!(await dialogs.confirm({ ... }))) return;`.
 */

export interface Question {
  title: string;
  /** What happens, when the title doesn't say it all. */
  text?: string;
  /** The button that does it. */
  action: string;
  /** For what ends, removes or refuses something: the button isn't the usual orange. */
  stop?: boolean;
  /** The button that doesn't. "Cancel" would mislead when the question is about cancelling. */
  dismiss?: string;
}

export interface NoteQuestion extends Question {
  /** Asks for a few words too. */
  note: { label: string; maxLength: number };
}

export interface Asked {
  id: number;
  question: Question | NoteQuestion;
  /** The note ("" without one), or null when they chose not to. */
  answer: (note: string | null) => void;
}

export interface OverlayState {
  asked: Asked | null;
  toast: { id: number; text: string } | null;
}

export const NOTHING_SHOWN: OverlayState = { asked: null, toast: null };
export const TOAST_MS = 2_800;

let state = NOTHING_SHOWN;
let lastId = 0;
let toastTimer: ReturnType<typeof setTimeout> | undefined;
const listeners = new Set<() => void>();

function set(change: Partial<OverlayState>): void {
  state = { ...state, ...change };
  listeners.forEach((listener) => listener());
}

export function readOverlays(): OverlayState {
  return state;
}

export function subscribeOverlays(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function ask(question: Question | NoteQuestion): Promise<string | null> {
  // One at a time: a new question takes the place of one still open.
  state.asked?.answer(null);
  return new Promise((resolve) => {
    const id = ++lastId;
    const answer = (note: string | null) => {
      if (state.asked?.id === id) set({ asked: null });
      resolve(note);
    };
    set({ asked: { id, question, answer } });
  });
}

export const dialogs = {
  /** True once they press the action. */
  async confirm(question: Question): Promise<boolean> {
    return (await ask(question)) !== null;
  },
  /** What they wrote, trimmed ("" for nothing), or null when they chose not to. */
  async prompt(question: NoteQuestion): Promise<string | null> {
    return (await ask(question))?.trim() ?? null;
  },
  /** Says something worked, for a few seconds. Never for errors, which must stay to be read. */
  toast(text: string): void {
    clearTimeout(toastTimer);
    set({ toast: { id: ++lastId, text } });
    toastTimer = setTimeout(() => set({ toast: null }), TOAST_MS);
  },
};
