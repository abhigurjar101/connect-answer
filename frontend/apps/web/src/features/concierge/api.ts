/** Calls to the concierge module of the API (`/api/v1/concierge/*`). */

const apiBase = (import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000").replace(/\/+$/, "");

export const CONTACT_FALLBACK = {
  email: "sales@connectanswer.com",
  phone: "(703) 629-7311",
};

export const FALLBACK_TEXT = `You can reach the team at ${CONTACT_FALLBACK.email} or ${CONTACT_FALLBACK.phone}.`;

export interface HistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export type ChatEvent =
  | { event: "delta"; text: string }
  | { event: "action"; section: string }
  | { event: "lead_saved" }
  | { event: "slots"; slots: { label: string }[] }
  | { event: "booked"; label: string }
  | { event: "error"; message: string }
  | { event: "done" };

async function errorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object") {
      const error = (body as { error?: unknown }).error;
      if (typeof error === "string") return error;
      if (error && typeof error === "object") {
        const message = (error as { message?: unknown }).message;
        if (typeof message === "string") return message;
      }
      const detail = (body as { detail?: unknown }).detail;
      if (typeof detail === "string") return detail;
    }
  } catch {
    // Not JSON; fall through to the generic message.
  }
  return fallback;
}

function toEvent(name: string, raw: string): ChatEvent | null {
  let data: Record<string, unknown> = {};
  try {
    const parsed: unknown = raw ? JSON.parse(raw) : {};
    if (parsed && typeof parsed === "object") data = parsed as Record<string, unknown>;
  } catch {
    return null;
  }
  switch (name) {
    case "delta":
      return typeof data.text === "string" ? { event: "delta", text: data.text } : null;
    case "action":
      return typeof data.section === "string" ? { event: "action", section: data.section } : null;
    case "lead_saved":
      return { event: "lead_saved" };
    case "slots": {
      const slots = Array.isArray(data.slots)
        ? data.slots.flatMap((slot: unknown) => {
            const label = (slot as { label?: unknown } | null)?.label;
            return typeof label === "string" ? [{ label }] : [];
          })
        : [];
      return { event: "slots", slots };
    }
    case "booked":
      return typeof data.label === "string" ? { event: "booked", label: data.label } : null;
    case "error":
      return {
        event: "error",
        message: typeof data.message === "string" ? data.message : `Something went wrong. ${FALLBACK_TEXT}`,
      };
    case "done":
      return { event: "done" };
    default:
      return null;
  }
}

/** Posts the conversation and reads the Server-Sent Events reply. */
export async function streamChat(
  messages: HistoryMessage[],
  onEvent: (event: ChatEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const response = await fetch(`${apiBase}/api/v1/concierge/chat`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "text/event-stream" },
    body: JSON.stringify({ messages }),
    signal,
  });
  if (!response.ok || !response.body) {
    throw new Error(
      await errorMessage(response, `I'm having trouble answering right now. ${FALLBACK_TEXT}`),
    );
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const flush = (frame: string) => {
    let name = "message";
    const data: string[] = [];
    for (const line of frame.split("\n")) {
      if (line.startsWith("event:")) name = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
    }
    const event = toEvent(name, data.join("\n"));
    if (event) onEvent(event);
  };

  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      flush(buffer.slice(0, boundary));
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) flush(buffer);
}

export interface LeadInput {
  name: string;
  email: string;
  company: string;
  message: string;
  /** Hidden field that only bots fill in. */
  website: string;
}

export async function submitLead(input: LeadInput): Promise<void> {
  const response = await fetch(`${apiBase}/api/v1/concierge/lead`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    throw new Error(await errorMessage(response, `That didn't send. ${FALLBACK_TEXT}`));
  }
}

export interface VoiceCallConsent {
  version: string;
  text: string;
}

/** The wording a visitor agrees to, exactly as the server will record it. */
export async function fetchVoiceCallConsent(signal?: AbortSignal): Promise<VoiceCallConsent> {
  const response = await fetch(`${apiBase}/api/v1/concierge/voice-call/consent`, {
    ...(signal ? { signal } : {}),
  });
  if (!response.ok) throw new Error(`The call form isn't available. ${FALLBACK_TEXT}`);
  const body: unknown = await response.json();
  const { version, text } = (body ?? {}) as Partial<VoiceCallConsent>;
  if (typeof version !== "string" || typeof text !== "string") {
    throw new Error(`The call form isn't available. ${FALLBACK_TEXT}`);
  }
  return { version, text };
}

export interface VoiceCallInput {
  name: string;
  phone: string;
  consent: boolean;
  consent_version: string;
  /** Hidden field that only bots fill in. */
  website: string;
}

/** Asks the AI assistant to call the visitor. Resolves once the call has been placed. */
export async function requestVoiceCall(input: VoiceCallInput): Promise<void> {
  const response = await fetch(`${apiBase}/api/v1/concierge/voice-call`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    throw new Error(await errorMessage(response, `We couldn't place the call. ${FALLBACK_TEXT}`));
  }
}
