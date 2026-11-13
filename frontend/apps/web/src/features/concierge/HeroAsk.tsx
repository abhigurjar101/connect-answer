import { useState } from "react";
import type { FormEvent } from "react";

import { chat } from "./store";
import "./concierge.css";

const CHIPS = ["What can your AI employees do?", "What does the Voice Agent do?", "Book a call"];

/** The "Need a quick answer?" box in the hero. Asking opens the floating panel. */
export function HeroAsk() {
  const [draft, setDraft] = useState("");

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const text = draft.trim();
    if (!text) return;
    chat.open(text);
    setDraft("");
  };

  return (
    <div className="hero-ask" data-chat-surface>
      <form onSubmit={submit}>
        <label htmlFor="hero-ask-input">Need a quick answer?</label>
        <div className="hero-ask-row">
          <input
            id="hero-ask-input"
            type="text"
            value={draft}
            maxLength={2000}
            placeholder="Ask our AI guide anything"
            autoComplete="off"
            onChange={(event) => setDraft(event.target.value)}
          />
          <button type="submit" disabled={!draft.trim()}>
            Send
          </button>
        </div>
      </form>
      <div className="hero-ask-chips">
        {CHIPS.map((text) => (
          <button key={text} type="button" data-open-chat={text}>
            {text}
          </button>
        ))}
      </div>
    </div>
  );
}
