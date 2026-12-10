import {
  addMessagingBroadcastApiV1TenantsTenantIdMessagingBroadcastsPost,
  approveMessagingBroadcastApiV1TenantsTenantIdMessagingBroadcastsBroadcastIdApprovePost,
  cancelMessagingBroadcastApiV1TenantsTenantIdMessagingBroadcastsBroadcastIdCancelPost,
  changeMessagingBroadcastApiV1TenantsTenantIdMessagingBroadcastsBroadcastIdPut,
  getMessagingMessageApiV1TenantsTenantIdMessagingMessagesMessageIdGet,
  getMessagingSettingsApiV1TenantsTenantIdMessagingSettingsGet,
  listMessagingBroadcastsApiV1TenantsTenantIdMessagingBroadcastsGet,
  listMessagingDocumentLinksApiV1TenantsTenantIdMessagingDocumentLinksGet,
  listMessagingMessagesApiV1TenantsTenantIdMessagingMessagesGet,
  listMessagingTemplatesApiV1TenantsTenantIdMessagingTemplatesGet,
  lookupMessagingNumberApiV1TenantsTenantIdMessagingLookupPost,
  resendMessagingMessageApiV1TenantsTenantIdMessagingMessagesMessageIdResendPost,
  resetMessagingTemplateApiV1TenantsTenantIdMessagingTemplatesOwnerKeyChannelResetPost,
  revokeMessagingDocumentLinkApiV1TenantsTenantIdMessagingDocumentLinksLinkIdRevokePost,
  saveMessagingSettingsApiV1TenantsTenantIdMessagingSettingsPut,
  saveMessagingTemplateApiV1TenantsTenantIdMessagingTemplatesOwnerKeyChannelPut,
  sendMessagingDocumentApiV1TenantsTenantIdMessagingDocumentLinksPost,
  sendMessagingTextApiV1TenantsTenantIdMessagingTextsPost,
  type MessagingBroadcastBody,
  type MessagingBroadcastModel,
  type MessagingDocumentLinkModel,
  type MessagingMessageModel,
  type MessagingMessageResponse,
  type MessagingPhoneLineModel,
  type MessagingSettingsModel,
  type MessagingTemplateModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";
import { only, type Page } from "../records/hooks";

/** The messaging screens' calls: every message with its status, the wording of what is
 *  sent, and the quiet hours. */

export type Message = MessagingMessageModel;
export type MessageDetail = MessagingMessageResponse;
export type Template = MessagingTemplateModel;
export type MessagingSettings = MessagingSettingsModel;
export type Broadcast = MessagingBroadcastModel;
export type BroadcastInput = MessagingBroadcastBody;
export type DocumentLink = MessagingDocumentLinkModel;
export type PhoneLine = MessagingPhoneLineModel;

export const BROADCAST_STATUS: Record<string, string> = { draft: "Waiting for approval", approved: "Approved", cancelled: "Cancelled" };

export const PURPOSE: Record<string, string> = {
  transactional: "A reply or an update they asked for",
  care: "About their care or order",
  marketing: "Marketing",
};

export const LINE_TYPE: Record<string, string> = { mobile: "Mobile (takes texts)", landline: "Landline (no texts)", voip: "Internet phone", unknown: "Not known" };

export const MESSAGE_STATUS: Record<string, string> = {
  scheduled: "Scheduled",
  queued: "Queued",
  sent: "Sent",
  delivered: "Delivered",
  failed: "Failed",
  not_connected: "Not connected",
  held: "Held for quiet hours",
  no_consent: "No consent",
  cancelled: "Cancelled",
  blocked: "Blocked",
  received: "Received",
};

/** The statuses a message may be sent again from. */
export const RESENDABLE = ["failed", "blocked", "not_connected"];

const see = <T>(what: string, call: () => Promise<T>) => guarded("messaging.see", what, call);

/** The ways a message goes, for the channel filter on the list. */
export type MessageChannel = "text" | "email" | "fax" | "portal" | "voice";
export const MESSAGE_CHANNELS: { value: MessageChannel; label: string }[] = [
  { value: "text", label: "Text" },
  { value: "email", label: "Email" },
  { value: "fax", label: "Fax" },
  { value: "portal", label: "Portal" },
  { value: "voice", label: "Voice" },
];

export const fetchMessages = (
  tenantId: string,
  search: { contact_id?: string; record_type?: string; record_id?: string; channel?: string; limit?: number; offset?: number },
): Promise<Page<Message>> =>
  see("the messages", () =>
    listMessagingMessagesApiV1TenantsTenantIdMessagingMessagesGet(
      tenantId,
      only({ ...search, channel: (search.channel || undefined) as MessageChannel | undefined }),
    ),
  ).then((found) => ({
    rows: found.messages,
    total: found.total,
  }));

export const fetchMessage = (tenantId: string, id: string) => see("this message", () => getMessagingMessageApiV1TenantsTenantIdMessagingMessagesMessageIdGet(tenantId, id));

export const resendMessage = (tenantId: string, id: string) =>
  guarded("messaging.send", "sending messages again", () => resendMessagingMessageApiV1TenantsTenantIdMessagingMessagesMessageIdResendPost(tenantId, id));

export const fetchTemplates = (tenantId: string, owner = "") =>
  see("the templates", () => listMessagingTemplatesApiV1TenantsTenantIdMessagingTemplatesGet(tenantId, owner ? { owner } : undefined)).then((found) => found.templates);

export const saveTemplate = (tenantId: string, template: Pick<Template, "owner" | "key" | "channel">, body: string) =>
  guarded("messaging.templates.change", "changing templates", () =>
    saveMessagingTemplateApiV1TenantsTenantIdMessagingTemplatesOwnerKeyChannelPut(tenantId, template.owner, template.key, template.channel, { body }),
  );

export const resetTemplate = (tenantId: string, template: Pick<Template, "owner" | "key" | "channel">) =>
  guarded("messaging.templates.change", "resetting templates", () =>
    resetMessagingTemplateApiV1TenantsTenantIdMessagingTemplatesOwnerKeyChannelResetPost(tenantId, template.owner, template.key, template.channel),
  );

export const fetchSettings = (tenantId: string) => see("the quiet hours", () => getMessagingSettingsApiV1TenantsTenantIdMessagingSettingsGet(tenantId));

export const saveSettings = (tenantId: string, quietStart: string, quietEnd: string, keywordReplies?: boolean) =>
  guarded("messaging.settings.change", "changing the quiet hours", () =>
    saveMessagingSettingsApiV1TenantsTenantIdMessagingSettingsPut(
      tenantId,
      keywordReplies === undefined ? { quiet_start: quietStart, quiet_end: quietEnd } : { quiet_start: quietStart, quiet_end: quietEnd, keyword_replies: keywordReplies },
    ),
  );

/* ---------- a person's own text, a document by secure link, the number lookup ---------- */

const send = <T>(what: string, call: () => Promise<T>) => guarded("messaging.send", what, call);

export const sendText = (tenantId: string, contactId: string, body: string, purpose: "transactional" | "care" | "marketing") =>
  send("sending texts", () => sendMessagingTextApiV1TenantsTenantIdMessagingTextsPost(tenantId, { contact_id: contactId, body: body.trim(), purpose }));

export const sendDocument = (tenantId: string, contactId: string, documentId: string, days: number) =>
  send("sending documents by text", () => sendMessagingDocumentApiV1TenantsTenantIdMessagingDocumentLinksPost(tenantId, { contact_id: contactId, document_id: documentId, days }));

export const fetchDocumentLinks = (tenantId: string, contactId: string) =>
  see("the document links", () => listMessagingDocumentLinksApiV1TenantsTenantIdMessagingDocumentLinksGet(tenantId, { contact_id: contactId })).then((found) => found.links);

export const revokeLink = (tenantId: string, id: string) => send("taking links back", () => revokeMessagingDocumentLinkApiV1TenantsTenantIdMessagingDocumentLinksLinkIdRevokePost(tenantId, id));

/** Answer a number that texted in and is not tied to a patient yet: a reply only, while its
 *  last text came in within 30 days and it has not said STOP. */
export const sendNumberText = (tenantId: string, number: string, body: string) =>
  send("sending texts", () => apiCall<Message>(`/tenants/${tenantId}/messaging/numbers/texts`, { method: "POST", body: { number, body: body.trim() } }));

/** A person's own mark on a texting conversation: a patient's, or a number's. */
export interface ConversationMark {
  contact_id: string | null;
  number: string;
  unread: boolean;
  archived: boolean;
  favourite: boolean;
  updated_at: string;
}

export const fetchMarks = (tenantId: string, contactIds: string[], numbers: string[]) =>
  see("your marks", () =>
    apiCall<{ marks: ConversationMark[] }>(`/tenants/${tenantId}/messaging/conversation-marks/lookup`, {
      method: "POST",
      body: { contact_ids: contactIds.slice(0, 200), numbers: numbers.slice(0, 200) },
    }),
  ).then((found) => found.marks);

export const saveMark = (
  tenantId: string,
  target: { contact_id: string | null; number: string },
  change: { unread?: boolean; archived?: boolean; favourite?: boolean },
) => see("your marks", () => apiCall<ConversationMark>(`/tenants/${tenantId}/messaging/conversation-marks`, { method: "PUT", body: { ...target, ...change } }));

export const lookupNumber = (tenantId: string, number: string) => send("looking up numbers", () => lookupMessagingNumberApiV1TenantsTenantIdMessagingLookupPost(tenantId, { number: number.trim() }));

/* ---------- broadcasts ---------- */

export const fetchBroadcasts = (tenantId: string, search: { status?: string; limit?: number; offset?: number }): Promise<Page<Broadcast>> =>
  see("the broadcasts", () => listMessagingBroadcastsApiV1TenantsTenantIdMessagingBroadcastsGet(tenantId, only({ ...search }))).then((found) => ({ rows: found.broadcasts, total: found.total }));

export const saveBroadcast = (tenantId: string, input: BroadcastInput, id = "") =>
  send("writing broadcasts", () =>
    id ? changeMessagingBroadcastApiV1TenantsTenantIdMessagingBroadcastsBroadcastIdPut(tenantId, id, input) : addMessagingBroadcastApiV1TenantsTenantIdMessagingBroadcastsPost(tenantId, input),
  );

export const approveBroadcast = (tenantId: string, id: string) =>
  guarded("messaging.broadcasts.approve", "approving broadcasts", () => approveMessagingBroadcastApiV1TenantsTenantIdMessagingBroadcastsBroadcastIdApprovePost(tenantId, id));

export const cancelBroadcast = (tenantId: string, id: string, reason: string) =>
  send("cancelling broadcasts", () => cancelMessagingBroadcastApiV1TenantsTenantIdMessagingBroadcastsBroadcastIdCancelPost(tenantId, id, { reason: reason.trim() }));
