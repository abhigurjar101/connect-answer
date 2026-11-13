/**
 * One conversation shared by every chat mount on the page (floating panel,
 * embedded copy, hero ask box). Kept in sessionStorage so it survives reloads
 * within the tab and is gone when the tab closes.
 */
import { CONTACT_FALLBACK, FALLBACK_TEXT, streamChat, type HistoryMessage } from "./api";
import { sectionLabel, showSection } from "./sections";
import { speak, stopSpeaking } from "./speech";

export interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  /** Small green notes under a reply, e.g. "Opened: Sam and Jess". */
  notes: string[];
  /** Open call times offered as buttons under this reply. */
  slots: string[];
  error?: boolean;
  pending?: boolean;
}

export interface ChatSnapshot {
  messages: ChatMessage[];
  busy: boolean;
  open: boolean;
  readAloud: boolean;
}

const STORAGE_KEY = "connect-answer.concierge.v1";

export const PREVIEW_REPLY = `This is a shared preview of the site, so the live AI guide isn't connected here. To talk with the Connect Answer team, email ${CONTACT_FALLBACK.email} or call ${CONTACT_FALLBACK.phone}.`;

/** True when the page is a static preview with no server behind it. */
export function isStaticPreview(): boolean {
  return (
    document.querySelector('meta[name="ca-preview"]')?.getAttribute("content") === "static"
  );
}

function load(): ChatMessage[] {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.flatMap((item: unknown, index) => {
      const entry = item as Partial<ChatMessage> | null;
      if (!entry || (entry.role !== "user" && entry.role !== "assistant")) return [];
      if (typeof entry.content !== "string") return [];
      return [
        {
          id: index + 1,
          role: entry.role,
          content: entry.content,
          notes: Array.isArray(entry.notes) ? entry.notes.filter((n) => typeof n === "string") : [],
          slots: Array.isArray(entry.slots) ? entry.slots.filter((s) => typeof s === "string") : [],
        },
      ];
    });
  } catch {
    return [];
  }
}

let state: ChatSnapshot = { messages: load(), busy: false, open: false, readAloud: false };
let nextId = state.messages.length + 1;
let controller: AbortController | null = null;
const listeners = new Set<() => void>();

function persist(messages: ChatMessage[]) {
  try {
    const kept = messages
      .filter((message) => !message.error && !message.pending)
      .map(({ role, content, notes, slots }) => ({ role, content, notes, slots }));
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(kept));
  } catch {
    // Storage can be unavailable (private windows); the chat still works.
  }
}

function set(patch: Partial<ChatSnapshot>) {
  state = { ...state, ...patch };
  if (patch.messages) persist(state.messages);
  listeners.forEach((listener) => listener());
}

function patchMessage(id: number, change: (message: ChatMessage) => ChatMessage) {
  set({ messages: state.messages.map((message) => (message.id === id ? change(message) : message)) });
}

function addNote(id: number, note: string) {
  patchMessage(id, (message) => ({ ...message, notes: [...message.notes, note] }));
}

/** What the model sees: text plus a record of what the page showed the visitor. */
function toHistory(messages: ChatMessage[]): HistoryMessage[] {
  return messages
    .filter((message) => !message.error && !message.pending)
    .map((message) => {
      let content = message.content.trim();
      if (message.role === "assistant") {
        if (message.slots.length) {
          content += `\n(Open times shown as buttons: ${message.slots.join("; ")})`;
        }
        for (const note of message.notes) content += `\n(${note})`;
      }
      return { role: message.role, content: content.trim() };
    })
    .filter((message) => message.content);
}

function pushError(text: string) {
  set({
    messages: [
      ...state.messages,
      { id: nextId++, role: "assistant", content: text, notes: [], slots: [], error: true },
    ],
  });
}

async function run() {
  const history = toHistory(state.messages);
  const replyId = nextId++;
  set({
    busy: true,
    messages: [
      ...state.messages,
      { id: replyId, role: "assistant", content: "", notes: [], slots: [], pending: true },
    ],
  });

  const current = new AbortController();
  controller = current;
  let failure: string | null = null;

  try {
    if (isStaticPreview()) {
      patchMessage(replyId, (message) => ({ ...message, content: PREVIEW_REPLY }));
    } else {
      await streamChat(
        history,
        (event) => {
          switch (event.event) {
            case "delta":
              patchMessage(replyId, (message) => ({
                ...message,
                content: message.content + event.text,
              }));
              break;
            case "action": {
              showSection(event.section);
              const label = sectionLabel(event.section);
              if (label) addNote(replyId, `Opened: ${label}`);
              break;
            }
            case "lead_saved":
              addNote(replyId, "Sent to the Connect Answer team");
              break;
            case "slots":
              patchMessage(replyId, (message) => ({
                ...message,
                slots: event.slots.map((slot) => slot.label),
              }));
              break;
            case "booked":
              set({ messages: state.messages.map((message) => ({ ...message, slots: [] })) });
              addNote(replyId, `Call requested: ${event.label}`);
              break;
            case "error":
              failure = event.message;
              break;
            case "done":
              break;
          }
        },
        current.signal,
      );
    }
  } catch (error) {
    if (current.signal.aborted) return;
    failure =
      error instanceof Error && error.message && error.name !== "TypeError"
        ? error.message
        : `I couldn't reach the server. ${FALLBACK_TEXT}`;
  } finally {
    if (controller === current) controller = null;
  }

  if (current.signal.aborted) return;

  const reply = state.messages.find((message) => message.id === replyId);
  const empty = !reply || (!reply.content.trim() && !reply.notes.length && !reply.slots.length);
  set({
    busy: false,
    messages: empty
      ? state.messages.filter((message) => message.id !== replyId)
      : state.messages.map((message) =>
          message.id === replyId ? { ...message, pending: false } : message,
        ),
  });
  if (failure || empty) {
    pushError(failure ?? `No reply came back. ${FALLBACK_TEXT}`);
  } else if (state.readAloud && reply) {
    speak(reply.content);
  }
}

export const chat = {
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  getSnapshot(): ChatSnapshot {
    return state;
  },
  send(text: string) {
    const content = text.trim().slice(0, 2000);
    if (!content || state.busy) return;
    stopSpeaking();
    set({
      messages: [
        ...state.messages.filter((message) => !message.error),
        { id: nextId++, role: "user", content, notes: [], slots: [] },
      ],
    });
    void run();
  },
  /** Re-sends the last question after an error. */
  retry() {
    if (state.busy) return;
    const messages = state.messages.filter((message) => !message.error);
    if (messages[messages.length - 1]?.role !== "user") return;
    set({ messages });
    void run();
  },
  reset() {
    controller?.abort();
    controller = null;
    stopSpeaking();
    set({ messages: [], busy: false });
  },
  /** Opens the floating panel, optionally asking a question straight away. */
  open(text?: string) {
    set({ open: true });
    if (text) chat.send(text);
  },
  close() {
    set({ open: false });
  },
  setReadAloud(on: boolean) {
    if (!on) stopSpeaking();
    set({ readAloud: on });
  },
};
