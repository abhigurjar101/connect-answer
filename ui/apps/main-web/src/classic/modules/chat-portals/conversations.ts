import type { Message } from "../../../features/messaging/api";

/**
 * The old Patient Dashboard listed one conversation per patient (or, for a number not yet
 * tied to a patient, per phone number). The new API keeps every text as a message with its
 * contact and address, so the list is built here from the texts: grouped by contact, else
 * by number, newest first.
 */
export interface Conversation {
  /** `c:<contact id>` or `n:<number>`. */
  key: string;
  contactId: string | null;
  address: string;
  last: Message;
  count: number;
  /** Texts in from the patient since the last text out: the old "not responded". */
  waiting: number;
  /** When the oldest unanswered text came in. */
  waitingSince: string | null;
}

export const isInbound = (message: Message) => message.direction === "inbound" || message.direction === "in";

const at = (message: Message) => message.sent_at ?? message.created_at;

export function conversationsOf(messages: Message[]): Conversation[] {
  const texts = messages.filter((message) => message.channel === "sms" || message.channel === "text" || message.channel === "mms");
  const sorted = [...texts].sort((a, b) => at(a).localeCompare(at(b)));
  const found = new Map<string, Conversation>();
  for (const message of sorted) {
    const key = message.contact_id ? `c:${message.contact_id}` : `n:${message.address}`;
    const current = found.get(key);
    const waiting = isInbound(message) ? (current?.waiting ?? 0) + 1 : 0;
    const waitingSince = isInbound(message) ? (current?.waiting ? current.waitingSince : at(message)) : null;
    found.set(key, {
      key,
      contactId: message.contact_id,
      address: message.address || current?.address || "",
      last: message,
      count: (current?.count ?? 0) + 1,
      waiting,
      waitingSince,
    });
  }
  return [...found.values()].sort((a, b) => at(b.last).localeCompare(at(a.last)));
}

export const lastAt = (conversation: Conversation) => at(conversation.last);

export type NotResponded = "" | "oldest" | "newest";

/** Keeps the conversations waiting for a reply, oldest or newest wait first. */
export function notResponded(list: Conversation[], order: NotResponded): Conversation[] {
  if (!order) return list;
  const waiting = list.filter((conversation) => conversation.waiting > 0);
  return waiting.sort((a, b) => {
    const left = a.waitingSince ?? "";
    const right = b.waitingSince ?? "";
    return order === "oldest" ? left.localeCompare(right) : right.localeCompare(left);
  });
}
