import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { FormEvent, ReactNode } from "react";

import { canListen, canSpeak, listen } from "./speech";
import { chat, type ChatMessage } from "./store";
import "./concierge.css";

export const GREETING =
  "Hi, I'm Connect Answer's AI guide. Need a quick answer? Ask me anything about our AI employees, or I can book you a call with the team.";

const STARTERS = [
  "What can your AI employees do?",
  "Show me the DME workflows",
  "What does the Voice Agent do?",
  "Book a call with the team",
];

export function useChat() {
  return useSyncExternalStore(chat.subscribe, chat.getSnapshot);
}

/** Renders **bold** inside a line. React escapes the text, so no HTML is injected. */
function inline(text: string): ReactNode[] {
  return text
    .split(/(\*\*[^*]+\*\*)/g)
    .filter(Boolean)
    .map((part, index) =>
      part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
        <strong key={index}>{part.slice(2, -2)}</strong>
      ) : (
        <span key={index}>{part}</span>
      ),
    );
}

/** Supports paragraphs, **bold**, and "-" bullet lines. */
function RichText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let bullets: string[] = [];
  const flush = () => {
    if (!bullets.length) return;
    blocks.push(
      <ul key={`list-${blocks.length}`}>
        {bullets.map((item, index) => (
          <li key={index}>{inline(item)}</li>
        ))}
      </ul>,
    );
    bullets = [];
  };
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (line.startsWith("- ")) {
      bullets.push(line.slice(2));
      continue;
    }
    flush();
    if (line) blocks.push(<p key={`p-${blocks.length}`}>{inline(line)}</p>);
  }
  flush();
  return <>{blocks}</>;
}

function Bubble({ message, busy }: { message: ChatMessage; busy: boolean }) {
  if (message.role === "user") {
    return <li className="cw-msg cw-user">{message.content}</li>;
  }
  if (message.error) {
    return (
      <li className="cw-msg cw-assistant cw-error" role="alert">
        <p>{message.content}</p>
        <button type="button" className="cw-retry" onClick={() => chat.retry()} disabled={busy}>
          Try again
        </button>
      </li>
    );
  }
  const waiting = message.pending && !message.content;
  return (
    <li className="cw-msg cw-assistant">
      {waiting ? (
        <span className="cw-typing" role="status" aria-label="The AI guide is typing">
          <i />
          <i />
          <i />
        </span>
      ) : (
        <RichText text={message.content} />
      )}
      {message.notes.map((note) => (
        <p key={note} className="cw-note">
          {note}
        </p>
      ))}
      {message.slots.length ? (
        <div className="cw-slots">
          {message.slots.map((label) => (
            <button key={label} type="button" disabled={busy} onClick={() => chat.send(`Book ${label}`)}>
              {label}
            </button>
          ))}
        </div>
      ) : null}
    </li>
  );
}

function Icon({ path }: { path: string }) {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={path} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

const ICONS = {
  speaker: "M4 9v6h4l5 4V5L8 9H4zm12.5-.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12",
  muted: "M4 9v6h4l5 4V5L8 9H4zm13 0 4 6m0-6-4 6",
  fresh: "M4 5v5h5M20 19v-5h-5M5.5 15a7 7 0 0 0 12 2.5M18.500 9a7 7 0 0 0-12-2.500",
  close: "M6 6l12 12M18 6 6 18",
  mic: "M12 4a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V7a3 3 0 0 0-3-3zM6 11a6 6 0 0 0 12 0M12 17v3",
  send: "M5 12h13M12 5l7 7-7 7",
};

export function ChatWidget({
  variant,
  autoFocus = false,
}: {
  variant: "floating" | "embedded";
  autoFocus?: boolean;
}) {
  const { messages, busy, readAloud } = useChat();
  const [draft, setDraft] = useState("");
  const [listening, setListening] = useState(false);
  const logRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const stopRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    const log = logRef.current;
    if (log) log.scrollTop = log.scrollHeight;
  }, [messages]);

  useEffect(() => {
    if (autoFocus) inputRef.current?.focus();
  }, [autoFocus]);

  useEffect(() => () => stopRef.current?.(), []);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (busy || !draft.trim()) return;
    chat.send(draft);
    setDraft("");
  };

  const toggleMic = () => {
    if (listening) {
      stopRef.current?.();
      return;
    }
    setListening(true);
    stopRef.current = listen(
      (text) => {
        // A spoken question gets a spoken answer.
        chat.setReadAloud(true);
        chat.send(text);
      },
      () => {
        setListening(false);
        stopRef.current = null;
      },
    );
  };

  return (
    <section className={`cw cw-${variant}`} aria-label="Connect Answer AI guide">
      <header className="cw-head">
        <span className="cw-orb" aria-hidden="true" />
        <div className="cw-title">
          <strong>Connect Answer AI guide</strong>
          <span>
            <i className="cw-live" aria-hidden="true" />
            Live AI, not a recording
          </span>
        </div>
        <div className="cw-tools">
          {canSpeak ? (
            <button
              type="button"
              aria-pressed={readAloud}
              aria-label="Read replies aloud"
              title="Read replies aloud"
              onClick={() => chat.setReadAloud(!readAloud)}
            >
              <Icon path={readAloud ? ICONS.speaker : ICONS.muted} />
            </button>
          ) : null}
          <button type="button" aria-label="Start a new chat" title="New chat" onClick={() => chat.reset()}>
            <Icon path={ICONS.fresh} />
          </button>
          {variant === "floating" ? (
            <button type="button" aria-label="Close chat" title="Close" onClick={() => chat.close()}>
              <Icon path={ICONS.close} />
            </button>
          ) : null}
        </div>
      </header>

      <div className="cw-log" ref={logRef} role="log" aria-live="polite" tabIndex={0}>
        <ul>
          <li className="cw-msg cw-assistant">
            <p>{GREETING}</p>
          </li>
          {messages.map((message) => (
            <Bubble key={message.id} message={message} busy={busy} />
          ))}
        </ul>
        {messages.length === 0 ? (
          <div className="cw-chips">
            {STARTERS.map((text) => (
              <button key={text} type="button" onClick={() => chat.send(text)}>
                {text}
              </button>
            ))}
          </div>
        ) : null}
      </div>

      <form className="cw-input" onSubmit={submit}>
        {canListen ? (
          <button
            type="button"
            className="cw-mic"
            aria-pressed={listening}
            aria-label={listening ? "Stop listening" : "Ask by voice"}
            title="Ask by voice"
            onClick={toggleMic}
          >
            <Icon path={ICONS.mic} />
          </button>
        ) : null}
        <input
          ref={inputRef}
          type="text"
          value={draft}
          maxLength={2000}
          placeholder="Ask anything about Connect Answer"
          aria-label="Your question"
          autoComplete="off"
          onChange={(event) => setDraft(event.target.value)}
        />
        <button type="submit" className="cw-send" aria-label="Send" disabled={busy || !draft.trim()}>
          <Icon path={ICONS.send} />
        </button>
      </form>
      <p className="cw-foot">AI can make mistakes. Please don&apos;t share patient information.</p>
    </section>
  );
}
