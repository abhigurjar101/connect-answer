import { ApiError, apiCall } from "../../lib/api";

/**
 * Team chat and the notification bell. Staff routes are under `/tenants/{id}/chat` and
 * `/tenants/{id}/notifications`; an outside member's channel is opened with the link they
 * were emailed, under `/public/chat/{tenant}/{token}`.
 */

const base = (tenantId: string) => `/tenants/${tenantId}/chat`;
const bell = (tenantId: string) => `/tenants/${tenantId}/notifications`;
const door = (tenantId: string, token: string) =>
  `/public/chat/${tenantId}/${encodeURIComponent(token)}`;

export interface ChatChannel {
  id: string;
  kind: "channel" | "direct";
  name: string;
  title: string;
  topic: string;
  private: boolean;
  archived: boolean;
  created_at: string;
  unread: number;
  last_post_at: string | null;
  member: boolean;
  admin: boolean;
  favourite: boolean;
  email_notice: boolean;
  /** The channel has a picture. */
  picture?: boolean;
  /** The kind of record the channel is about (`contact`), or empty. */
  record_type?: string;
  record_id?: string | null;
  /** About a record: the team's own or with outside people. */
  audience?: "team" | "external" | null;
}

export interface ChatChannels {
  channels: ChatChannel[];
  browse: ChatChannel[];
}

export interface ChatMember {
  who: string;
  name: string;
  kind: "staff" | "guest";
  kind_label: string;
  admin: boolean;
  joined_at: string;
  last_read_at: string | null;
}

export interface ChatChannelDetail {
  channel: ChatChannel;
  members: ChatMember[];
}

export interface ChatPost {
  id: string;
  channel_id: string;
  channel_title: string;
  author: string;
  author_name: string;
  author_kind: "staff" | "guest";
  mine: boolean;
  body: string;
  mentions: string[];
  everyone: boolean;
  created_at: string;
  edited_at: string | null;
  deleted: boolean;
  files?: ChatFile[];
}

export interface ChatPosts {
  posts: ChatPost[];
  more: boolean;
}

export interface ChatPerson {
  user_id: string;
  name: string;
}

export interface ChatGuestInvite {
  name: string;
  email: string;
  emailed: boolean;
  link: string;
}

export interface ChatSettings {
  notice_minutes: number;
  updated_at: string | null;
}

export interface ChatNotification {
  id: string;
  kind: string;
  kind_label: string;
  title: string;
  link: string;
  created_at: string;
  read: boolean;
}

export interface ChatNotifications {
  notifications: ChatNotification[];
  unread: number;
  chat_unread: number;
}

export interface ChatGuestRoom {
  channel_name: string;
  topic: string;
  archived: boolean;
  guest_name: string;
  email_notice: boolean;
  posts: ChatPost[];
  more: boolean;
  picture?: boolean;
}

export const fetchChannels = (tenantId: string) => apiCall<ChatChannels>(`${base(tenantId)}/channels`);

export const fetchChannel = (tenantId: string, channelId: string) =>
  apiCall<ChatChannelDetail>(`${base(tenantId)}/channels/${channelId}`);

/** The team conversation of a patient or an order: the one there is, or a new private one.
 *  Whoever opens it joins it. For a patient this is `openPatientChat(..., "team")`. */
export const openRecordChannel = (tenantId: string, recordType: "contact" | "order", recordId: string) =>
  apiCall<ChatChannel>(`${base(tenantId)}/records/${recordType}/${recordId}`, { method: "POST" });

export const createChannel = (
  tenantId: string,
  body: {
    name: string;
    topic: string;
    private: boolean;
    members: string[];
    record_type?: string;
    record_id?: string;
    audience?: "team" | "external";
  },
) => apiCall<ChatChannel>(`${base(tenantId)}/channels`, { method: "POST", body });

/** The channels about one record (a patient's "My Team" and "External" conversations)
 *  the signed-in person may read. */
export const fetchRecordChannels = (tenantId: string, recordType: string, recordId: string) =>
  apiCall<ChatChannel[]>(`${base(tenantId)}/records/${encodeURIComponent(recordType)}/${recordId}/channels`);

export const openDirect = (tenantId: string, people: string[]) =>
  apiCall<ChatChannel>(`${base(tenantId)}/direct`, { method: "POST", body: { people } });

export const changeChannel = (
  tenantId: string,
  channelId: string,
  body: { name: string; topic: string; private: boolean },
) => apiCall<ChatChannel>(`${base(tenantId)}/channels/${channelId}`, { method: "PUT", body });

export const archiveChannel = (tenantId: string, channelId: string, archived: boolean) =>
  apiCall<ChatChannel>(`${base(tenantId)}/channels/${channelId}/archive`, {
    method: "POST",
    body: { archived },
  });

export const joinChannel = (tenantId: string, channelId: string) =>
  apiCall<void>(`${base(tenantId)}/channels/${channelId}/join`, { method: "POST" });

export const leaveChannel = (tenantId: string, channelId: string) =>
  apiCall<void>(`${base(tenantId)}/channels/${channelId}/leave`, { method: "POST" });

export const addMembers = (tenantId: string, channelId: string, people: string[]) =>
  apiCall<{ count: number }>(`${base(tenantId)}/channels/${channelId}/members`, {
    method: "POST",
    body: { people },
  });

export const removeMember = (tenantId: string, channelId: string, who: string) =>
  apiCall<void>(`${base(tenantId)}/channels/${channelId}/members/${who}`, { method: "DELETE" });

export const setMemberAdmin = (tenantId: string, channelId: string, who: string, admin: boolean) =>
  apiCall<void>(`${base(tenantId)}/channels/${channelId}/members/${who}/role`, {
    method: "PUT",
    body: { admin },
  });

export const setMine = (
  tenantId: string,
  channelId: string,
  body: { favourite?: boolean; email_notice?: boolean },
) => apiCall<void>(`${base(tenantId)}/channels/${channelId}/mine`, { method: "PUT", body });

export const fetchPosts = (tenantId: string, channelId: string, before?: string) =>
  apiCall<ChatPosts>(
    `${base(tenantId)}/channels/${channelId}/posts${before ? `?before=${encodeURIComponent(before)}` : ""}`,
  );

export const writePost = (
  tenantId: string,
  channelId: string,
  body: { body: string; mentions: string[]; everyone: boolean },
) => apiCall<ChatPost>(`${base(tenantId)}/channels/${channelId}/posts`, { method: "POST", body });

/** A patient's two conversations: their team's, and the one outside members are invited to. */
export type PatientChatScope = "team" | "external";

export interface PatientChatCount {
  contact_id: string;
  team: number;
  external: number;
}

/** The patient's team or external conversation, made the first time anyone opens it; the
 *  person opening it joins it. Its messages go through the channel calls. */
export const openPatientChat = (tenantId: string, contactId: string, scope: PatientChatScope) =>
  apiCall<ChatChannel>(`${base(tenantId)}/patients/${contactId}/${scope}`, { method: "POST" });

/** What is unread for me in these patients' conversations (only the ones I am in). */
export const fetchPatientChatCounts = (tenantId: string, contactIds: string[]) =>
  apiCall<{ counts: PatientChatCount[] }>(`${base(tenantId)}/patients/counts`, {
    method: "POST",
    body: { contact_ids: contactIds },
  }).then((found) => found.counts);

export const markRead = (tenantId: string, channelId: string) =>
  apiCall<void>(`${base(tenantId)}/channels/${channelId}/read`, { method: "POST" });

export const editPost = (tenantId: string, postId: string, body: string) =>
  apiCall<ChatPost>(`${base(tenantId)}/posts/${postId}`, { method: "PUT", body: { body } });

export const deletePost = (tenantId: string, postId: string) =>
  apiCall<void>(`${base(tenantId)}/posts/${postId}`, { method: "DELETE" });

export const searchPosts = (tenantId: string, q: string) =>
  apiCall<ChatPosts>(`${base(tenantId)}/search?q=${encodeURIComponent(q)}`);

export const fetchChatPeople = (tenantId: string) =>
  apiCall<{ people: ChatPerson[] }>(`${base(tenantId)}/people`);

export const inviteGuest = (tenantId: string, channelId: string, name: string, email: string) =>
  apiCall<ChatGuestInvite>(`${base(tenantId)}/channels/${channelId}/guests`, {
    method: "POST",
    body: { name, email },
  });

export const fetchChatSettings = (tenantId: string) => apiCall<ChatSettings>(`${base(tenantId)}/settings`);

export const saveChatSettings = (tenantId: string, noticeMinutes: number) =>
  apiCall<ChatSettings>(`${base(tenantId)}/settings`, {
    method: "PUT",
    body: { notice_minutes: noticeMinutes },
  });

export const fetchNotifications = (tenantId: string) => apiCall<ChatNotifications>(bell(tenantId));

export const readNotifications = (tenantId: string, ids: string[] | null) =>
  apiCall<{ count: number }>(`${bell(tenantId)}/read`, { method: "POST", body: { ids } });

export const deleteNotification = (tenantId: string, id: string) =>
  apiCall<void>(`${bell(tenantId)}/${id}`, { method: "DELETE" });

export const openGuestRoom = (tenantId: string, token: string, before?: string) =>
  apiCall<ChatGuestRoom>(`${door(tenantId, token)}${before ? `?before=${encodeURIComponent(before)}` : ""}`);

export const guestWrite = (tenantId: string, token: string, body: string) =>
  apiCall<ChatPost>(`${door(tenantId, token)}/posts`, { method: "POST", body: { body } });

export const guestRead = (tenantId: string, token: string) =>
  apiCall<void>(`${door(tenantId, token)}/read`, { method: "POST" });

export const guestNotice = (tenantId: string, token: string, on: boolean) =>
  apiCall<void>(`${door(tenantId, token)}/notice`, { method: "PUT", body: { on } });

// ---- files, pictures, who is online, the website widget ---------------------------------

export interface ChatFile {
  id: string;
  name: string;
  content_type: string;
  size_bytes: number;
}

/** A file or a picture, base64, as the API hands it over. */
export interface ChatDownload {
  name: string;
  content_type: string;
  data: string;
}

export interface ChatUpload {
  name: string;
  content_type: string;
  data: string;
}

export interface ChatWebsite {
  enabled: boolean;
  origins: string[];
  answerer_ids: string[];
  greeting: string;
  text_check: boolean;
}

export interface ChatWidgetStart {
  organization: string;
  greeting: string;
  text_check: boolean;
  captcha_name: string;
  captcha_site_key: string;
}

export interface ChatWidgetCheck {
  check_id: string | null;
  sent: boolean;
  token: string;
  code: string;
}

/** What a shared file may be: what `documents` keeps. */
export const CHAT_FILE_TYPES = ["application/pdf", "image/png", "image/jpeg", "image/tiff", "text/plain"];
export const CHAT_FILE_LIMIT = 25 * 1024 * 1024;
export const CHAT_PICTURE_TYPES = ["image/png", "image/jpeg"];
export const CHAT_PICTURE_LIMIT = 2 * 1024 * 1024;

export const shareFiles = (tenantId: string, channelId: string, body: string, files: ChatUpload[]) =>
  apiCall<ChatPost>(`${base(tenantId)}/channels/${channelId}/files`, { method: "POST", body: { body, files } });

export const fetchChatFile = (tenantId: string, fileId: string) =>
  apiCall<ChatDownload>(`${base(tenantId)}/files/${fileId}`);

export const fetchPicture = (tenantId: string, channelId: string) =>
  apiCall<ChatDownload>(`${base(tenantId)}/channels/${channelId}/picture`);

export const setPicture = (tenantId: string, channelId: string, picture: ChatUpload | null) =>
  apiCall<void>(`${base(tenantId)}/channels/${channelId}/picture`, { method: "PUT", body: { picture } });

export const sayHere = (tenantId: string) =>
  apiCall<{ online: string[] }>(`${base(tenantId)}/presence`, { method: "POST" });

export const fetchWebsite = (tenantId: string) => apiCall<ChatWebsite>(`${base(tenantId)}/website`);

export const saveWebsite = (tenantId: string, body: ChatWebsite) =>
  apiCall<ChatWebsite>(`${base(tenantId)}/website`, { method: "PUT", body });

export const guestShareFiles = (tenantId: string, token: string, body: string, files: ChatUpload[]) =>
  apiCall<ChatPost>(`${door(tenantId, token)}/files`, { method: "POST", body: { body, files } });

export const guestFile = (tenantId: string, token: string, fileId: string) =>
  apiCall<ChatDownload>(`${door(tenantId, token)}/files/${fileId}`);

export const guestPicture = (tenantId: string, token: string) =>
  apiCall<ChatDownload>(`${door(tenantId, token)}/picture`);

const widget = (tenantId: string) => `/public/chat-widget/${tenantId}`;

export const widgetStart = (tenantId: string, origin: string) =>
  apiCall<ChatWidgetStart>(`${widget(tenantId)}/start`, { method: "POST", body: { origin } });

export const widgetCheck = (
  tenantId: string,
  body: { origin: string; name: string; email: string; phone: string; captcha: string },
) => apiCall<ChatWidgetCheck>(`${widget(tenantId)}/check`, { method: "POST", body });

export const widgetVerify = (tenantId: string, body: { origin: string; check_id: string; code: string }) =>
  apiCall<{ token: string }>(`${widget(tenantId)}/verify`, { method: "POST", body });

/** A picture as something an <img> can show. */
export const pictureUrl = (found: ChatDownload) => `data:${found.content_type};base64,${found.data}`;

/** Hands the person a downloaded file. */
export function saveDownload(found: ChatDownload) {
  const bytes = Uint8Array.from(atob(found.data), (char) => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = found.name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Files chosen in the page, read as base64; refuses a type or size the server would. */
export async function readUploads(files: File[], types: string[], limit: number): Promise<ChatUpload[]> {
  const read: ChatUpload[] = [];
  for (const file of files) {
    if (!types.includes(file.type)) throw new ApiError(400, "file_refused", `${file.name}: choose a PDF, a picture or a text file.`);
    if (file.size > limit) throw new ApiError(400, "file_refused", `${file.name} is larger than ${Math.round(limit / 1024 / 1024)} MB.`);
    read.push({ name: file.name, content_type: file.type, data: await readBase64(file) });
  }
  return read;
}

function readBase64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result ?? "");
      resolve(text.slice(text.indexOf(",") + 1));
    };
    reader.onerror = () => reject(reader.error ?? new Error("The file could not be read."));
    reader.readAsDataURL(file);
  });
}

export function sizeLabel(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** Oldest first, for reading top to bottom. */
export function inOrder(posts: ChatPost[]): ChatPost[] {
  return [...posts].sort((a, b) => a.created_at.localeCompare(b.created_at));
}

/** Join a newer page onto what is shown, without repeating a message. */
export function merged(shown: ChatPost[], fresh: ChatPost[]): ChatPost[] {
  const byId = new Map(shown.map((post) => [post.id, post]));
  for (const post of fresh) byId.set(post.id, post);
  return inOrder([...byId.values()]);
}
