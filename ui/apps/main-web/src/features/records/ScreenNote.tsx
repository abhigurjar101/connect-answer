import { ChevronDown, ChevronRight } from "lucide-react";
import { useId, useState } from "react";
import { Link } from "react-router";

/**
 * "About this screen": a one-line note under a page title that opens to say what the
 * screen is for, what happens there, and which screen follows. The words live in one
 * content file per feature area (a `NoteBook`), never in the screen, so they are edited
 * in one place. Open or closed is remembered per screen in this browser when storage
 * allows; without storage the note still works and starts closed.
 */

export interface ScreenNoteText {
  /** The screen's name, as the screen shows it. */
  title: string;
  /** One sentence: what the screen is for. */
  purpose: string;
  /** Up to five short lines: what happens here and what the person does. */
  bullets?: string[];
  /** The screen that follows in the flow, when there is one. */
  next?: string;
  /** The button text. "About this screen" unless the note is about a part of a screen. */
  label?: string;
}

export interface NoteBook<K extends string = string> {
  /** Names the area in the remembered open or closed choice. */
  area: string;
  /** A page that explains the whole flow of the area, linked from every note. */
  guide?: { to: string; label: string };
  notes: Record<K, ScreenNoteText>;
}

/** Keeps the keys of a content file exact, so a screen cannot name a note that is not there. */
export function defineNotes<K extends string>(book: NoteBook<K>): NoteBook<K> {
  return book;
}

export const MAX_NOTE_BULLETS = 5;

const storageKey = (area: string, id: string) => `connect.note.${area}.${id}`;

function readOpen(key: string): boolean {
  try {
    return window.localStorage.getItem(key) === "open";
  } catch {
    return false;
  }
}

function writeOpen(key: string, open: boolean) {
  try {
    if (open) window.localStorage.setItem(key, "open");
    else window.localStorage.removeItem(key);
  } catch {
    // Storage can be blocked. The choice then lasts until the page is left.
  }
}

function Note({ book, text, storage }: { book: NoteBook; text: ScreenNoteText; storage: string }) {
  const [open, setOpen] = useState(() => readOpen(storage));
  const bodyId = useId();
  const label = text.label ?? "About this screen";
  const toggle = () => {
    writeOpen(storage, !open);
    setOpen(!open);
  };
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <section className="ws-about" aria-label={`${label}: ${text.title}`}>
      <button type="button" className="ws-about-toggle" aria-expanded={open} aria-controls={open ? bodyId : undefined} onClick={toggle}>
        <Chevron size={16} aria-hidden="true" focusable="false" />
        {label}
      </button>
      {/* Not in the page while closed, so its words never stand in for the screen's own. */}
      {open ? (
      <div id={bodyId} className="ws-about-body">
        <p>{text.purpose}</p>
        {text.bullets?.length ? (
          <ul>
            {text.bullets.slice(0, MAX_NOTE_BULLETS).map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        ) : null}
        {text.next || book.guide ? (
          <p className="ws-about-next">
            {text.next ? (
              <span>
                <strong>Next:</strong> {text.next}
              </span>
            ) : null}
            {book.guide ? <Link to={book.guide.to}>{book.guide.label}</Link> : null}
          </p>
        ) : null}
      </div>
      ) : null}
    </section>
  );
}

/** The note for one screen, by its key in the area's content file. */
export function ScreenNote<K extends string>({ book, id }: { book: NoteBook<K>; id: K }) {
  const text = book.notes[id];
  if (!text) return null;
  const storage = storageKey(book.area, id);
  // Keyed by screen, so a screen that switches its note (a tab) reads that note's own choice.
  return <Note key={storage} book={book as NoteBook} text={text} storage={storage} />;
}
