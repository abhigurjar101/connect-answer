import { useEffect, useRef, useState } from "react";

import { ChatWidget, useChat } from "./ChatWidget";
import { chat } from "./store";

/**
 * The floating launcher and panel. Render once per page.
 *
 * Also wires up every `data-open-chat="some text"` button on the page, and
 * hides the launcher while another way to ask (`data-chat-surface`) is on
 * screen, so there are never two ways to ask visible at once.
 */
export function ChatLauncher() {
  const { open } = useChat();
  const [tucked, setTucked] = useState(false);
  const launcherRef = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);

  useEffect(() => {
    const onClick = (event: MouseEvent) => {
      const trigger = (event.target as Element | null)?.closest?.("[data-open-chat]");
      if (!trigger) return;
      event.preventDefault();
      chat.open(trigger.getAttribute("data-open-chat") ?? undefined);
    };
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") chat.close();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  useEffect(() => {
    if (wasOpen.current && !open) launcherRef.current?.focus();
    wasOpen.current = open;
  }, [open]);

  useEffect(() => {
    const surfaces = Array.from(document.querySelectorAll("[data-chat-surface]"));
    if (!surfaces.length || typeof IntersectionObserver === "undefined") return;
    const visible = new Set<Element>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) visible.add(entry.target);
          else visible.delete(entry.target);
        }
        setTucked(visible.size > 0);
      },
      { threshold: 0.25 },
    );
    surfaces.forEach((surface) => observer.observe(surface));
    return () => observer.disconnect();
  }, []);

  return (
    <>
      <button
        ref={launcherRef}
        type="button"
        className="cw-launch"
        hidden={open || tucked}
        aria-haspopup="dialog"
        onClick={() => chat.open()}
      >
        <span className="cw-wave" aria-hidden="true">
          👋
        </span>
        Need a quick answer?
      </button>
      {open ? (
        <div className="cw-float" role="dialog" aria-label="Chat with the Connect Answer AI guide">
          <ChatWidget variant="floating" autoFocus />
        </div>
      ) : null}
    </>
  );
}
