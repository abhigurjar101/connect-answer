import { api, apiCall } from "../../lib/api";

/** Calls to Sam's routes of the API (`/api/v1/tenants/{id}/sales-agent/...`). */

export interface SamSettings {
  agent_name: string;
  business_name: string;
  from_name: string;
  reply_to: string;
  mailing_address: string;
  time_zone: string;
  mode: "manual" | "automatic";
  test_mode: boolean;
  test_address: string;
  follow_up_gap_days: number;
  max_touches: number;
  daily_cap: number;
  window_start: string;
  window_end: string;
  /** Read only. Start and Pause change it. */
  running: boolean;
  track_opens: boolean;
  summary: "off" | "daily" | "weekly";
  signature: string;
  booking_url: string;
  append_booking: boolean;
  /** What makes a lead hot: interested, call_request, question, booking_click, any_reply. */
  hot_on: string[];
  /** Who Connect Answer emails when a lead turns hot. */
  notify_emails: string[];
  /** Who gets the weekly report from Connect Answer. */
  report_emails: string[];
  weekly_report: boolean;
  /** Weekdays Sam may send by itself, Monday 0 to Sunday 6. Never empty. */
  send_days: number[];
}

export interface ChecklistItem {
  key: string;
  title: string;
  detail: string;
  state: "done" | "todo";
}

export interface SamOverview {
  hired: boolean;
  /** Whether the organization is paying for Sam. Sam cannot be used until it is. */
  paid: boolean;
  hired_at: string | null;
  can_manage: boolean;
  settings: SamSettings | null;
  checklist: { items: ChecklistItem[]; done: number; total: number; ready: boolean } | null;
  active_leads: number;
  stopped_leads: number;
  template_saved: boolean;
  time_zones: string[];
}

export interface Lead {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  company: string;
  status: "active" | "do_not_contact" | "unsubscribed" | "bounced" | "replied";
  source: string;
  created_at: string;
  title: string;
  phone: string;
  website: string;
  city: string;
  industry: string;
  notes: string;
  /** Details Sam filled in by guessing, for the person to check. */
  guessed: string[];
  template_id: string | null;
  group_ids: string[];
  /** A team inbox such as info@, not a person. */
  shared_inbox: boolean;
  /** Why Sam stopped trying to email this lead ("Stopped after 3 failed tries: ..."), or empty. */
  send_problem?: string;
  /** The organization Sam linked this person to, and its name. */
  org_id?: string | null;
  org_name?: string;
  /** Why this person may have moved to another organization, or empty. */
  moved?: string;
  custom_fields?: Record<string, string>;
  phone_e164?: string;
}

export interface LeadInput {
  email: string;
  first_name: string;
  last_name: string;
  company: string;
}

export interface LeadPage {
  items: Lead[];
  total: number;
}

export interface ImportResult {
  added: number;
  duplicates: number;
  suppressed: number;
  repeated: number;
  invalid_total: number;
  invalid: { line: number; reason: string }[];
}

export interface SamEmail {
  saved: boolean;
  subject: string;
  body: string;
  merge_fields: string[];
  max_words: number;
  max_chars: number;
  max_subject: number;
}

export interface EmailPreview {
  subject: string;
  body: string;
  missing: string[];
}

const base = (tenantId: string) => `/tenants/${tenantId}/sales-agent`;

export const fetchSam = (tenantId: string) => apiCall<SamOverview>(base(tenantId));

export const hireSam = (tenantId: string, businessName: string) =>
  apiCall<SamOverview>(`${base(tenantId)}/hire`, {
    method: "POST",
    body: { business_name: businessName },
  });

export const saveSamSettings = (tenantId: string, body: SamSettings) =>
  apiCall<SamOverview>(`${base(tenantId)}/settings`, { method: "PUT", body });

export const fetchLeads = (
  tenantId: string,
  query: string,
  limit: number,
  filters: { groupId?: string; needs?: boolean; offset?: number } = {},
) => {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  if (filters.groupId) params.set("group_id", filters.groupId);
  if (filters.needs) params.set("needs", "true");
  if (filters.offset) params.set("offset", String(filters.offset));
  return apiCall<LeadPage>(`${base(tenantId)}/leads?${params.toString()}`);
};

export const addLead = (tenantId: string, body: LeadInput) =>
  apiCall<Lead>(`${base(tenantId)}/leads`, { method: "POST", body });

export const importLeads = (tenantId: string, csv: string) =>
  apiCall<ImportResult>(`${base(tenantId)}/leads/import`, { method: "POST", body: { csv } });

export const setDoNotContact = (tenantId: string, leadId: string, stop: boolean) =>
  apiCall<Lead>(`${base(tenantId)}/leads/${leadId}/do-not-contact`, {
    method: "PUT",
    body: { stop },
  });

export const fetchSamEmail = (tenantId: string) => apiCall<SamEmail>(`${base(tenantId)}/email`);

export const saveSamEmail = (tenantId: string, body: { subject: string; body: string }) =>
  apiCall<SamEmail>(`${base(tenantId)}/email`, { method: "PUT", body });

export const previewSamEmail = (tenantId: string) =>
  apiCall<EmailPreview>(`${base(tenantId)}/email/preview`);

export interface Mailbox {
  state: "none" | "app_saved" | "connected" | "needs_reconnect" | "needs_it_setup";
  client_id: string;
  /** The address Sam sends from, or empty. For a shared mailbox, the shared address. */
  address: string;
  /** The address to add to the Google OAuth client as an authorized redirect URI. */
  redirect_uri: string;
  /** False when this server cannot store secrets safely yet. */
  available: boolean;
  /** Whether Sam may see replies. False until the person approves it. */
  can_read: boolean;
  provider: "google" | "microsoft";
  /** own, or shared: a shared mailbox the person sends as. */
  mailbox_type: "own" | "shared";
  /** Who signed in, when that is not the address mail goes out from. */
  connected_user: string;
  /** A personal Outlook.com or Hotmail account. */
  personal: boolean;
  /** Whether Microsoft mailboxes can be connected on this server. */
  microsoft_available: boolean;
  /** The most Sam sends a day from this mailbox, when the mailbox sets a lower limit. */
  daily_cap_limit: number | null;
}

export interface MicrosoftConnect {
  mailbox_type: "own" | "shared";
  shared_address: string;
  read_replies: boolean;
  login_hint?: string;
}

/** Where to send the person to sign in with Microsoft. */
export const connectMicrosoft = (tenantId: string, body: MicrosoftConnect) =>
  apiCall<{ url: string }>(`${base(tenantId)}/mailbox/microsoft/connect`, {
    method: "POST",
    body,
  });

export interface AdminConsent {
  url: string;
  subject: string;
  body: string;
}

/** The link an IT administrator opens to approve Sam, and an email asking them to. */
export const fetchAdminConsent = (tenantId: string) =>
  apiCall<AdminConsent>(`${base(tenantId)}/mailbox/microsoft/admin-consent`);

/** After IT gives "Send As" on the shared mailbox: try again. */
export const checkSharedMailbox = (tenantId: string) =>
  apiCall<Mailbox>(`${base(tenantId)}/mailbox/microsoft/check`, { method: "POST" });

export const fetchMailbox = (tenantId: string) => apiCall<Mailbox>(`${base(tenantId)}/mailbox`);

export const saveMailboxApp = (
  tenantId: string,
  body: { client_id: string; client_secret: string },
) => apiCall<Mailbox>(`${base(tenantId)}/mailbox/app`, { method: "PUT", body });

/** Where to send the person so they can approve sending from their Google mailbox. */
export const connectMailbox = (tenantId: string) =>
  apiCall<{ url: string }>(`${base(tenantId)}/mailbox/connect`, { method: "POST" });

export const disconnectMailbox = (tenantId: string) =>
  apiCall<Mailbox>(`${base(tenantId)}/mailbox`, { method: "DELETE" });

export interface SendRow {
  id: string;
  to_address: string;
  subject: string;
  /** `unknown`: it got stuck while sending; Sam is checking the mailbox's Sent folder. */
  status: "sending" | "sent" | "failed" | "skipped" | "unknown";
  is_test: boolean;
  error: string;
  created_at: string;
}

export interface SendOverview {
  /** What stops a run now, each as a sentence the customer can act on. */
  blockers: string[];
  test_mode: boolean;
  test_address: string;
  waiting: number;
  follow_ups_due: number;
  running: boolean;
  mode: string;
  sent_today: number;
  daily_cap: number;
  remaining_today: number;
  next_run: number;
  recent: SendRow[];
  /** What stops a single test email. A test needs less than a run. */
  test_blockers: string[];
}

export interface RunOutcome {
  sent: number;
  failed: number;
  skipped: number;
  stopped: string;
  test: boolean;
  remaining_today: number;
  overview: SendOverview;
}

export const fetchSend = (tenantId: string) => apiCall<SendOverview>(`${base(tenantId)}/send`);

export const sendTestEmail = (tenantId: string) =>
  apiCall<{ to_address: string }>(`${base(tenantId)}/send/test`, { method: "POST" });

export const startSending = (tenantId: string) =>
  apiCall<SendOverview>(`${base(tenantId)}/send/start`, { method: "POST" });

export const pauseSending = (tenantId: string) =>
  apiCall<SendOverview>(`${base(tenantId)}/send/pause`, { method: "POST" });

export interface FollowUps {
  items: { touch: number; subject: string; body: string }[];
  max_touches: number;
}

export const fetchFollowUps = (tenantId: string) =>
  apiCall<FollowUps>(`${base(tenantId)}/follow-ups`);

export const saveFollowUp = (
  tenantId: string,
  touch: number,
  body: { subject: string; body: string },
) => apiCall<FollowUps>(`${base(tenantId)}/follow-ups/${touch}`, { method: "PUT", body });

export const deleteFollowUp = (tenantId: string, touch: number) =>
  apiCall<FollowUps>(`${base(tenantId)}/follow-ups/${touch}`, { method: "DELETE" });

export const runSend = (tenantId: string) =>
  apiCall<RunOutcome>(`${base(tenantId)}/send`, { method: "POST" });

export interface ReplyItem {
  id: string;
  lead_id: string;
  lead_email: string;
  lead_name: string;
  subject: string;
  /** A short preview, never the whole message. */
  snippet: string;
  kind: string;
  received_at: string;
  by_hand: boolean;
  /** A reply to a test email: shown, but it changes nothing about the lead. */
  is_test?: boolean;
}

export const fetchReplies = (tenantId: string, kind: string) =>
  apiCall<{ items: ReplyItem[]; kinds: string[] }>(
    `${base(tenantId)}/replies${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`,
  );

export const checkReplies = (tenantId: string) =>
  apiCall<{ found: number; stopped: number; hot: number; reason: string; test?: number; problem?: boolean }>(
    `${base(tenantId)}/replies/check`,
    { method: "POST" },
  );

export interface Handoff {
  id: string;
  lead_id: string;
  lead_email: string;
  lead_name: string;
  company: string;
  status: "new" | "accepted" | "scheduled" | "won" | "lost" | "returned";
  meeting_at: string | null;
  what_they_said: string;
  created_at: string;
  /** What made the lead hot: a reply kind, or booking_click. */
  reason: string;
  team_replied_at: string | null;
  reminded_at: string | null;
  notified_at: string | null;
  /** Sam's summary for whoever takes over: who, where, what they said (quoted), and a
   *  suggested next step. */
  summary?: {
    who: string;
    org: string;
    said: string;
    quotes: string[];
    next_step: string;
    kind: string;
    confidence: number;
  } | null;
}

export const fetchHandoffs = (tenantId: string, includeReturned: boolean) =>
  apiCall<{ items: Handoff[] }>(`${base(tenantId)}/handoffs?include_returned=${includeReturned}`);

export const updateHandoff = (
  tenantId: string,
  id: string,
  action: string,
  meetingAt?: string,
) =>
  apiCall<Handoff>(`${base(tenantId)}/handoffs/${id}`, {
    method: "PUT",
    body: { action, meeting_at: meetingAt ?? null },
  });

export interface Today {
  sent: number;
  opened: number;
  clicked: number;
  replies: number;
  hot: number;
  failed: number;
  waiting: number;
  /** False when this server is only reachable on this computer, so opens can't be counted. */
  opens_counted?: boolean;
}

export interface ContactRow {
  lead_id: string;
  email: string;
  name: string;
  company: string;
  status: string;
  emails_sent: number;
  last_sent_at: string | null;
  opens: number;
  clicks: number;
  reply: string;
  converted: boolean;
}

export interface ResultFilters {
  query: string;
  from: string;
  to: string;
  includeTest: boolean;
  includeScanners: boolean;
}

/** A date from the page ("2026-11-17") as the start of that day in the person's own time. */
const startOf = (day: string) => new Date(`${day}T00:00:00`).toISOString();
const endOf = (day: string) => {
  const next = new Date(`${day}T00:00:00`);
  next.setDate(next.getDate() + 1);
  return next.toISOString();
};

function filterQuery(filters: ResultFilters): string {
  const query = new URLSearchParams();
  if (filters.query.trim()) query.set("q", filters.query.trim());
  if (filters.from) query.set("since", startOf(filters.from));
  if (filters.to) query.set("until", endOf(filters.to));
  if (filters.includeTest) query.set("include_test", "true");
  if (filters.includeScanners) query.set("include_scanners", "true");
  return query.toString();
}

export const fetchToday = (tenantId: string, includeScanners: boolean, includeTest = false) =>
  apiCall<Today>(
    `${base(tenantId)}/report/today?include_scanners=${includeScanners}&include_test=${includeTest}`,
  );

export const fetchContacts = (
  tenantId: string,
  filters: ResultFilters,
  limit: number,
  offset: number,
) =>
  apiCall<{ items: ContactRow[]; total: number }>(
    `${base(tenantId)}/report/contacts?${filterQuery(filters)}&limit=${limit}&offset=${offset}`,
  );

export const sendSummaryNow = (tenantId: string) =>
  apiCall<{ sent: boolean }>(`${base(tenantId)}/report/summary`, { method: "POST" });


/** Where the spreadsheet is downloaded from. The session cookie goes with the click. */
export const csvUrl = (tenantId: string, filters: ResultFilters) =>
  api.url(`${base(tenantId)}/report.csv?${filterQuery(filters)}`);

export interface Fact {
  id: string;
  kind: string;
  text: string;
  source_id: string | null;
  pinned: boolean;
}

export interface BrainState {
  facts: Fact[];
  sources: { id: string; kind: string; label: string; created_at: string }[];
  used: number;
  budget: number;
  kinds: string[];
  max_fact: number;
  style: string;
  /** Uses of the AI left this month. */
  left: Record<"draft" | "ask" | "learn" | "style", number>;
  limits: Record<string, number>;
  enough: boolean;
  ai_available: boolean;
}

export const fetchBrain = (tenantId: string) => apiCall<BrainState>(`${base(tenantId)}/brain`);

export const addFact = (tenantId: string, kind: string, text: string, pinned: boolean) =>
  apiCall<Fact>(`${base(tenantId)}/brain/facts`, { method: "POST", body: { kind, text, pinned } });

export const editFact = (
  tenantId: string,
  id: string,
  kind: string,
  text: string,
  pinned: boolean,
) =>
  apiCall<Fact>(`${base(tenantId)}/brain/facts/${id}`, {
    method: "PUT",
    body: { kind, text, pinned },
  });

export const deleteFact = (tenantId: string, id: string) =>
  apiCall<void>(`${base(tenantId)}/brain/facts/${id}`, { method: "DELETE" });

export const learnFromSource = (
  tenantId: string,
  body: { source: "typed" | "website" | "document"; text?: string; url?: string; label?: string },
) =>
  apiCall<{ added: number; dropped: number; used_ai: boolean }>(`${base(tenantId)}/brain/learn`, {
    method: "POST",
    body,
  });

export const forgetSource = (tenantId: string, id: string) =>
  apiCall<void>(`${base(tenantId)}/brain/sources/${id}`, { method: "DELETE" });

export const askSam = (tenantId: string, question: string) =>
  apiCall<{ answer: string; known: boolean }>(`${base(tenantId)}/brain/ask`, {
    method: "POST",
    body: { question },
  });

export const saveStyle = (tenantId: string, rules: string) =>
  apiCall<{ rules: string }>(`${base(tenantId)}/style`, { method: "PUT", body: { rules } }).then(
    (saved) => saved.rules,
  );

export const learnStyle = (tenantId: string, samples: string) =>
  apiCall<{ rules: string }>(`${base(tenantId)}/style/learn`, {
    method: "POST",
    body: { samples },
  }).then((saved) => saved.rules);

export const draftEmail = (tenantId: string, goal: string) =>
  apiCall<{ subject: string; body: string; left: number }>(`${base(tenantId)}/email/draft`, {
    method: "POST",
    body: { goal },
  });

// Several emails and groups

export interface SavedEmail {
  id: string;
  name: string;
  subject: string;
  body: string;
  is_default: boolean;
  updated_at: string;
}

export interface SavedEmails {
  items: SavedEmail[];
  max_templates: number;
  merge_fields: string[];
  max_words: number;
  max_chars: number;
  max_subject: number;
}

export const fetchEmails = (tenantId: string) => apiCall<SavedEmails>(`${base(tenantId)}/templates`);

export const addEmail = (tenantId: string, body: { name: string; subject: string; body: string }) =>
  apiCall<SavedEmail>(`${base(tenantId)}/templates`, { method: "POST", body });

export const updateEmail = (
  tenantId: string,
  id: string,
  body: { name: string; subject: string; body: string },
) => apiCall<SavedEmail>(`${base(tenantId)}/templates/${id}`, { method: "PUT", body });

export const makeDefaultEmail = (tenantId: string, id: string) =>
  apiCall<SavedEmails>(`${base(tenantId)}/templates/${id}/default`, { method: "POST" });

export const deleteEmail = (tenantId: string, id: string) =>
  apiCall<SavedEmails>(`${base(tenantId)}/templates/${id}`, { method: "DELETE" });

export const previewEmail = (tenantId: string, templateId: string, leadId?: string) =>
  apiCall<EmailPreview>(
    `${base(tenantId)}/email/preview?template_id=${templateId}${leadId ? `&lead_id=${leadId}` : ""}`,
  );

export interface Group {
  id: string;
  name: string;
  template_id: string | null;
  size: number;
}

export const fetchGroups = (tenantId: string) =>
  apiCall<{ items: Group[] }>(`${base(tenantId)}/groups`).then((found) => found.items);

export const addGroup = (tenantId: string, name: string, templateId: string | null) =>
  apiCall<Group>(`${base(tenantId)}/groups`, {
    method: "POST",
    body: { name, template_id: templateId },
  });

export const updateGroup = (tenantId: string, id: string, name: string, templateId: string | null) =>
  apiCall<Group>(`${base(tenantId)}/groups/${id}`, {
    method: "PUT",
    body: { name, template_id: templateId },
  });

export const deleteGroup = (tenantId: string, id: string) =>
  apiCall<void>(`${base(tenantId)}/groups/${id}`, { method: "DELETE" });

export const changeMembers = (tenantId: string, id: string, leadIds: string[], add: boolean) =>
  apiCall<{ changed: number; group: Group }>(
    `${base(tenantId)}/groups/${id}/members${add ? "" : "/remove"}`,
    { method: "POST", body: { lead_ids: leadIds } },
  );

// Leads: editing and files

export interface LeadEdit extends LeadInput {
  title: string;
  phone: string;
  website: string;
  city: string;
  industry: string;
  notes: string;
  custom_fields?: Record<string, string>;
  template_id: string | null;
}

export const updateLead = (tenantId: string, id: string, body: LeadEdit) =>
  apiCall<Lead>(`${base(tenantId)}/leads/${id}`, { method: "PUT", body });

export interface FilePreview {
  kind: string;
  headers: string[];
  sample: string[][];
  rows: number;
  mapping: string[];
  made_up_headers: boolean;
  fields: string[];
}

export interface FileImportResult extends ImportResult {
  guessed: Record<string, number>;
  incomplete: number;
  shared_inboxes: number;
  group_id: string | null;
  group_name: string;
}

/** A file as base64, read in the browser. */
export async function fileContent(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let start = 0; start < bytes.length; start += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(start, start + 0x8000));
  }
  return btoa(binary);
}

export const previewLeadFile = (tenantId: string, filename: string, content: string) =>
  apiCall<FilePreview>(`${base(tenantId)}/leads/files/preview`, {
    method: "POST",
    body: { filename, content },
  });

export const importLeadFile = (
  tenantId: string,
  body: {
    filename: string;
    content: string;
    mapping: string[];
    fill_gaps: boolean;
    group_id: string | null;
    new_group: string;
  },
) => apiCall<FileImportResult>(`${base(tenantId)}/leads/files/import`, { method: "POST", body });

// Sending to a group or chosen leads

export const runSendTo = (
  tenantId: string,
  body: { group_id?: string | null; lead_ids?: string[] | null; template_id?: string | null },
) => apiCall<RunOutcome>(`${base(tenantId)}/send`, { method: "POST", body });

export const sendTestOf = (tenantId: string, templateId: string | null) =>
  apiCall<{ to_address: string }>(`${base(tenantId)}/send/test`, {
    method: "POST",
    body: { template_id: templateId },
  });

// Reading the whole website

export interface Crawl {
  id: string;
  url: string;
  status: "queued" | "running" | "done" | "failed";
  pages_found: number;
  pages_read: number;
  facts_added: number;
  error: string;
  created_at: string;
  finished_at: string | null;
}

export interface Person {
  name: string;
  role: string;
}

export interface BusinessProfile {
  found: boolean;
  name: string;
  summary: string;
  services: string[];
  audience: string;
  owner: Person | null;
  team: Person[];
  emails: string[];
  phones: string[];
  address: string;
  hours: string;
  pricing: string[];
  locations: string[];
  proof: string[];
  missing: string[];
  crawls: Crawl[];
}

export const readWebsite = (tenantId: string, url: string) =>
  apiCall<Crawl>(`${base(tenantId)}/brain/crawl`, { method: "POST", body: { url } });

export const fetchProfile = (tenantId: string) =>
  apiCall<BusinessProfile>(`${base(tenantId)}/brain/profile`);

// Weekly reports

export interface WeekNumbers {
  sent: number;
  first_emails: number;
  follow_ups: number;
  opened: number;
  clicked: number;
  replies: number;
  hot: number;
  failed: number;
  unsubscribed: number;
  bounced: number;
  new_leads: number;
  team_replies: number;
  waiting: number;
}

export interface WeeklyReport {
  id: string | null;
  period_start: string;
  period_end: string;
  numbers: WeekNumbers;
  emails: { name: string; sent: number; opened: number; replied: number }[];
  replies_by_kind: Record<string, number>;
  hot: { name: string; company: string; reason: string; status: string }[];
  summary: string;
  suggestions: string[];
  emailed_at: string | null;
}

export interface WeeklyItem {
  id: string;
  period_start: string;
  period_end: string;
  sent: number;
  replies: number;
  hot: number;
  emailed_at: string | null;
}

export const fetchWeeklyReports = (tenantId: string) =>
  apiCall<{ items: WeeklyItem[] }>(`${base(tenantId)}/reports`).then((found) => found.items);

export const fetchThisWeek = (tenantId: string) =>
  apiCall<WeeklyReport>(`${base(tenantId)}/reports/this-week`);

export const fetchWeeklyReport = (tenantId: string, id: string) =>
  apiCall<WeeklyReport>(`${base(tenantId)}/reports/${id}`);
