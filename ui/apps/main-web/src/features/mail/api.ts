import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";

/**
 * Mail: the organization's shared mailboxes and each person's own, read and sent through its
 * Microsoft 365 account. Routes are under `/tenants/{id}/messaging/mailboxes`; the classic
 * Mail screen uses the same ones.
 */

const base = (tenantId: string) => `/tenants/${tenantId}/messaging/mailboxes`;
const box = (tenantId: string, mailboxId: string) => `${base(tenantId)}/${mailboxId}`;
const q = (params: Record<string, string | number | boolean>) =>
  Object.entries(params)
    .filter(([, value]) => value !== "" && value !== false)
    .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`)
    .join("&");

export interface Mailbox {
  id: string;
  address: string;
  display_name: string;
  kind: "shared" | "personal" | string;
  owner_user_id: string | null;
  member_ids: string[];
  enabled: boolean;
  usable: boolean;
}

export interface Mailboxes {
  connected: boolean;
  mailboxes: Mailbox[];
}

export interface MailFolder {
  id: string;
  name: string;
  unread: number;
  total: number;
  parent_id: string;
  well_known: string;
}

export interface MailAddress {
  address: string;
  name: string;
}

export interface MailSummary {
  id: string;
  subject: string;
  sender: MailAddress;
  received_at: string;
  preview: string;
  read: boolean;
  has_attachments: boolean;
  flagged: boolean;
}

export interface MailList {
  messages: MailSummary[];
  next_token: string;
}

export interface MailFileInfo {
  id: string;
  name: string;
  content_type: string;
  size: number;
}

export interface MailMessage {
  id: string;
  folder_id: string;
  subject: string;
  sender: MailAddress;
  to: MailAddress[];
  cc: MailAddress[];
  bcc: MailAddress[];
  received_at: string;
  body: string;
  read: boolean;
  attachments: MailFileInfo[];
  conversation_id: string;
}

export interface MailFile {
  name: string;
  content_type: string;
  data: string;
}

export interface MailDraft {
  to: string[];
  cc: string[];
  bcc: string[];
  subject: string;
  body: string;
  attachments: MailFile[];
}

/** What the server takes in one message (Microsoft's own limit for a simple send). */
export const MAIL_FILES_LIMIT = 3 * 1024 * 1024;

const inBox = <T>(what: string, call: () => Promise<T>) => guarded("messaging.mailbox.use", what, call);
const settings = <T>(call: () => Promise<T>) => guarded("messaging.mailbox.settings", "the mailbox settings", call);

export const fetchMyMailboxes = (tenantId: string) => inBox("mail", () => apiCall<Mailboxes>(base(tenantId)));

export const fetchFolders = (tenantId: string, mailboxId: string) =>
  inBox("this mailbox", () => apiCall<{ folders: MailFolder[] }>(`${box(tenantId, mailboxId)}/folders`)).then((found) => found.folders);

export const fetchMail = (
  tenantId: string,
  mailboxId: string,
  search: { folder_id: string; page_token?: string; search?: string; unread_only?: boolean; limit?: number },
) =>
  inBox("this mailbox", () =>
    apiCall<MailList>(
      `${box(tenantId, mailboxId)}/messages?${q({
        folder_id: search.folder_id,
        page_token: search.page_token ?? "",
        search: search.search?.trim() ?? "",
        unread_only: search.unread_only ?? false,
        limit: search.limit ?? 25,
      })}`,
    ),
  );

export const fetchMailMessage = (tenantId: string, mailboxId: string, messageId: string) =>
  inBox("this message", () => apiCall<MailMessage>(`${box(tenantId, mailboxId)}/message?${q({ message_id: messageId })}`));

export const fetchMailFile = (tenantId: string, mailboxId: string, messageId: string, attachmentId: string) =>
  inBox("this attachment", () => apiCall<MailFile>(`${box(tenantId, mailboxId)}/attachment?${q({ message_id: messageId, attachment_id: attachmentId })}`));

export const sendMail = (tenantId: string, mailboxId: string, draft: MailDraft) =>
  inBox("sending mail", () => apiCall<void>(`${box(tenantId, mailboxId)}/send`, { method: "POST", body: draft }));

export const replyMail = (tenantId: string, mailboxId: string, body: { message_id: string; body: string; everyone: boolean; attachments: MailFile[] }) =>
  inBox("replying", () => apiCall<void>(`${box(tenantId, mailboxId)}/reply`, { method: "POST", body }));

export const forwardMail = (tenantId: string, mailboxId: string, body: { message_id: string; to: string[]; body: string; attachments: MailFile[] }) =>
  inBox("forwarding", () => apiCall<void>(`${box(tenantId, mailboxId)}/forward`, { method: "POST", body }));

export const moveMail = (tenantId: string, mailboxId: string, messageId: string, folderId: string) =>
  inBox("moving mail", () => apiCall<{ id: string }>(`${box(tenantId, mailboxId)}/move`, { method: "POST", body: { message_id: messageId, folder_id: folderId } }));

export const deleteMail = (tenantId: string, mailboxId: string, messageId: string) =>
  inBox("deleting mail", () => apiCall<void>(`${box(tenantId, mailboxId)}/delete`, { method: "POST", body: { message_id: messageId } }));

export const markMail = (tenantId: string, mailboxId: string, messageId: string, read: boolean) =>
  inBox("marking mail", () => apiCall<void>(`${box(tenantId, mailboxId)}/read`, { method: "POST", body: { message_id: messageId, read } }));

export const fetchMailboxSettings = (tenantId: string) => settings(() => apiCall<Mailboxes>(`${base(tenantId)}/settings`));

export const addMailbox = (
  tenantId: string,
  body: { address: string; display_name: string; kind: "shared" | "personal"; owner_user_id: string | null; member_ids: string[] },
) => settings(() => apiCall<Mailbox>(`${base(tenantId)}/settings`, { method: "POST", body }));

export const changeMailbox = (
  tenantId: string,
  mailboxId: string,
  body: { display_name?: string; owner_user_id?: string | null; member_ids?: string[]; enabled?: boolean },
) => settings(() => apiCall<Mailbox>(`${base(tenantId)}/settings/${mailboxId}`, { method: "PATCH", body }));

/** "a@x.com; b@y.com, c@z.com" as a list of addresses. */
export function addressList(text: string): string[] {
  return text
    .split(/[;,\s]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

export function addressText(people: MailAddress[]): string {
  return people.map((p) => (p.name && p.name !== p.address ? `${p.name} <${p.address}>` : p.address)).join("; ");
}

/** The order folders show in: Inbox first, then the usual ones, then the rest by name. */
const WELL_KNOWN = ["inbox", "drafts", "sentitems", "archive", "junkemail", "deleteditems"];
export function folderOrder(folders: MailFolder[]): MailFolder[] {
  const rank = (f: MailFolder) => {
    const at = WELL_KNOWN.indexOf(f.well_known);
    return at === -1 ? WELL_KNOWN.length : at;
  };
  return [...folders].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}
