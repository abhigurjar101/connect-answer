/**
 * Stateful MSW handlers for the Universal Document & Data Import workbench (`VITE_API_MOCKS=1`).
 * Enables full end-to-end interactive flows (Upload -> Analyze -> Map -> Deduplicate -> Preview ->
 * Confirm -> Summary, Uploaded Files, Change Audit Diff, Saved Templates, and Rollback) in the browser.
 */
import type {
  FieldDefinitionModel,
  ImportChangeModel,
  ImportFileModel,
  ImportJobModel,
  ImportRowModel,
  MappingProfileModel,
  OverviewResponse,
  RollbackResponse,
  UpdateMappingBody,
  UpdateRowBody,
} from "@connect/api-contracts";
import { http, HttpResponse } from "msw";

interface JobState {
  job: ImportJobModel;
  files: ImportFileModel[];
  rows: ImportRowModel[];
  changes: ImportChangeModel[];
  parsedHeaders: string[];
  parsedRows: Record<string, string>[];
}

const STANDARD_FIELDS: FieldDefinitionModel[] = [
  { key: "email", label: "Email", data_type: "email", required: false, is_custom: false, is_protected: false, aliases: ["e-mail", "email address", "work email"] },
  { key: "first_name", label: "First Name", data_type: "text", required: false, is_custom: false, is_protected: false, aliases: ["fname", "given name"] },
  { key: "last_name", label: "Last Name", data_type: "text", required: false, is_custom: false, is_protected: false, aliases: ["lname", "surname"] },
  { key: "company", label: "Company / Clinic", data_type: "text", required: false, is_custom: false, is_protected: false, aliases: ["organization", "clinic", "practice"] },
  { key: "title", label: "Job Title", data_type: "text", required: false, is_custom: false, is_protected: false, aliases: ["role", "position"] },
  { key: "phone", label: "Phone", data_type: "phone", required: false, is_custom: false, is_protected: false, aliases: ["mobile", "telephone", "fax"] },
  { key: "city", label: "City", data_type: "text", required: false, is_custom: false, is_protected: false, aliases: ["location"] },
  { key: "notes", label: "Notes", data_type: "text", required: false, is_custom: false, is_protected: false, aliases: ["comments"] },
];

const CUSTOM_FIELDS: FieldDefinitionModel[] = [
  { key: "custom.ehr_system", label: "EHR System", data_type: "text", required: false, is_custom: true, is_protected: false, aliases: ["ehr", "emr"] },
];

const HEADER_TO_FIELD: Record<string, { target: string; method: string; confidence: number }> = {
  email: { target: "email", method: "exact", confidence: 1 },
  "email address": { target: "email", method: "alias", confidence: 0.96 },
  "first name": { target: "first_name", method: "exact", confidence: 0.99 },
  first_name: { target: "first_name", method: "exact", confidence: 1 },
  "last name": { target: "last_name", method: "exact", confidence: 0.99 },
  last_name: { target: "last_name", method: "exact", confidence: 1 },
  company: { target: "company", method: "exact", confidence: 0.98 },
  clinic: { target: "company", method: "alias", confidence: 0.93 },
  organization: { target: "company", method: "alias", confidence: 0.94 },
  title: { target: "title", method: "exact", confidence: 0.98 },
  "job title": { target: "title", method: "alias", confidence: 0.95 },
  phone: { target: "phone", method: "exact", confidence: 0.99 },
  city: { target: "city", method: "exact", confidence: 0.98 },
  notes: { target: "notes", method: "exact", confidence: 0.96 },
  "ehr system": { target: "custom.ehr_system", method: "custom", confidence: 0.88 },
};

const SEED_PROFILES: MappingProfileModel[] = [
  {
    id: "prof-clinic-roster",
    entity_type: "outreach.lead",
    name: "Clinic Referral Roster",
    header_signature: "7f4e91c2a8b031d4",
    headers: ["Email", "First Name", "Last Name", "Clinic", "Phone", "EHR System"],
    mapping: {
      Email: "email",
      "First Name": "first_name",
      "Last Name": "last_name",
      Clinic: "company",
      Phone: "phone",
      "EHR System": "custom.ehr_system",
    },
    usage_count: 6,
    last_used_at: "2026-12-14T15:30:00Z",
  },
  {
    id: "prof-conference-scan",
    entity_type: "outreach.lead",
    name: "MedTrade Badge Scan CSV",
    header_signature: "3b19c08e44f219a7",
    headers: ["Email Address", "First Name", "Last Name", "Organization", "Job Title", "City"],
    mapping: {
      "Email Address": "email",
      "First Name": "first_name",
      "Last Name": "last_name",
      Organization: "company",
      "Job Title": "title",
      City: "city",
    },
    usage_count: 2,
    last_used_at: "2026-12-10T11:10:00Z",
  },
];

const seedJobId = "job-dme-q4-001";
const jobStore = new Map<string, JobState>([
  [
    seedJobId,
    {
      job: {
        id: seedJobId,
        entity_type: "outreach.lead",
        target_scope_id: "grp-referrals",
        origin: "wizard",
        source_name: "Q4 DME Referral Roster",
        status: "completed",
        conflict_policy: "enrich_missing",
        allow_blank_overwrite: false,
        options: {},
        mapping_config: {
          columns: [
            { column_index: 0, source_header: "Email", target_field: "email", confidence: 1, method: "exact" },
            { column_index: 1, source_header: "First Name", target_field: "first_name", confidence: 0.99, method: "exact" },
            { column_index: 2, source_header: "Clinic", target_field: "company", confidence: 0.94, method: "alias" },
            { column_index: 3, source_header: "EHR System", target_field: "custom.ehr_system", confidence: 0.88, method: "custom" },
          ],
          proposed_custom_fields: [],
        },
        summary_counts: {
          new: 3,
          enrich: 1,
          update: 0,
          potential_conflict: 0,
          duplicate: 1,
          stopped: 1,
          invalid: 0,
          skipped: 0,
          uncertain_ocr: 1,
          applied: 4,
          failed: 0,
        },
        mapping_profile_id: "prof-clinic-roster",
        cancel_requested: false,
        error_message: "",
        concurrency_token: "tok-seed-2",
        created_by: "00000000-0000-4000-8000-000000000001",
        created_at: "2026-12-15T14:20:00Z",
        started_at: "2026-12-15T14:20:05Z",
        completed_at: "2026-12-15T14:20:14Z",
        retention_expires_at: "2027-01-14T14:20:14Z",
      },
      files: [
        {
          id: "file-seed-1",
          original_filename: "q4_dme_referral_roster.xlsx",
          mime_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          file_sha256: "9b4f21c8e7a10456982bc139f7e01122a4d89e1f",
          size_bytes: 48640,
          av_scan_status: "clean",
          detected_encoding: "utf-8",
          sheet_metadata: [
            { name: "Referrals", row_count: 6, column_count: 4, headers: ["Email", "First Name", "Clinic", "EHR System"], selected: true },
          ],
          created_at: "2026-12-15T14:20:01Z",
        },
      ],
      rows: [
        {
          id: "row-seed-1",
          file_id: "file-seed-1",
          sheet_name: "Referrals",
          row_index: 1,
          raw_payload: { Email: "elena.ross@northclinic.example", "First Name": "Elena", Clinic: "North Valley Pulmonary", "EHR System": "Epic" },
          normalized_payload: { email: "elena.ross@northclinic.example", first_name: "Elena", company: "North Valley Pulmonary", "custom.ehr_system": "Epic" },
          identity_keys: { email: "elena.ross@northclinic.example" },
          classification: "new",
          matched_record_id: "",
          match_method: "",
          match_confidence: null,
          validation_errors: [],
          extraction_uncertainties: [],
          user_resolution: { action: "", target_record_id: "", field_overrides: {} },
          apply_status: "applied",
          apply_error: "",
        },
        {
          id: "row-seed-2",
          file_id: "file-seed-1",
          sheet_name: "Referrals",
          row_index: 2,
          raw_payload: { Email: "marcus.chen@sleepcare.example", "First Name": "Marcus", Clinic: "SleepCare Partners", "EHR System": "Athenahealth" },
          normalized_payload: { email: "marcus.chen@sleepcare.example", first_name: "Marcus", company: "SleepCare Partners", "custom.ehr_system": "Athenahealth" },
          identity_keys: { email: "marcus.chen@sleepcare.example" },
          classification: "enrich",
          matched_record_id: "lead-existing-1",
          match_method: "email",
          match_confidence: 1,
          validation_errors: [],
          extraction_uncertainties: [],
          user_resolution: { action: "", target_record_id: "lead-existing-1", field_overrides: {} },
          apply_status: "applied",
          apply_error: "",
        },
        {
          id: "row-seed-3",
          file_id: "file-seed-1",
          sheet_name: "Referrals",
          row_index: 3,
          raw_payload: { Email: "optout@medcenter.example", "First Name": "Jordan", Clinic: "MedCenter DME", "EHR System": "Cerner" },
          normalized_payload: { email: "optout@medcenter.example", first_name: "Jordan", company: "MedCenter DME", "custom.ehr_system": "Cerner" },
          identity_keys: { email: "optout@medcenter.example" },
          classification: "stopped",
          matched_record_id: "lead-stopped-9",
          match_method: "email",
          match_confidence: 1,
          validation_errors: [],
          extraction_uncertainties: [],
          user_resolution: { action: "", target_record_id: "lead-stopped-9", field_overrides: {} },
          apply_status: "skipped",
          apply_error: "",
        },
      ],
      changes: [
        {
          id: "chg-seed-1",
          import_row_id: "row-seed-1",
          entity_type: "outreach.lead",
          record_id: "lead-9041",
          operation: "create",
          before_snapshot: {},
          after_snapshot: {
            email: "elena.ross@northclinic.example",
            first_name: "Elena",
            company: "North Valley Pulmonary",
            "custom.ehr_system": "Epic",
          },
          changed_fields: ["email", "first_name", "company", "custom.ehr_system"],
          rolled_back_at: null,
          rollback_status: "applied",
          rollback_note: "",
          created_at: "2026-12-15T14:20:14Z",
        },
        {
          id: "chg-seed-2",
          import_row_id: "row-seed-2",
          entity_type: "outreach.lead",
          record_id: "lead-existing-1",
          operation: "enrich",
          before_snapshot: {
            email: "marcus.chen@sleepcare.example",
            first_name: "Marcus",
            company: "SleepCare Partners",
            "custom.ehr_system": "",
          },
          after_snapshot: {
            email: "marcus.chen@sleepcare.example",
            first_name: "Marcus",
            company: "SleepCare Partners",
            "custom.ehr_system": "Athenahealth",
          },
          changed_fields: ["custom.ehr_system"],
          rolled_back_at: null,
          rollback_status: "applied",
          rollback_note: "",
          created_at: "2026-12-15T14:20:14Z",
        },
      ],
      parsedHeaders: [],
      parsedRows: [],
    },
  ],
]);

let idCounter = 100;
const nextId = (prefix: string) => `${prefix}-${++idCounter}`;

function decodeUtf8Base64(b64: string): string {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return new TextDecoder("utf-8", { fatal: false }).decode(bytes).replace(/^\uFEFF/, "");
}

function splitCsvLine(line: string, delimiter: string): string[] {
  const out: string[] = [];
  let cur = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i]!;
    if (ch === '"') {
      if (inQuotes && line[i + 1] === '"') {
        cur += '"';
        i += 1;
      } else {
        inQuotes = !inQuotes;
      }
    } else if (ch === delimiter && !inQuotes) {
      out.push(cur.trim());
      cur = "";
    } else {
      cur += ch;
    }
  }
  out.push(cur.trim());
  return out;
}

function parseDelimitedText(text: string): { headers: string[]; rows: Record<string, string>[] } {
  const lines = text
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length < 1) return { headers: [], rows: [] };
  const delimiter = lines[0]!.includes("\t") ? "\t" : ",";
  const headers = splitCsvLine(lines[0]!, delimiter);
  const rows = lines.slice(1, 101).map((line) => {
    const cells = splitCsvLine(line, delimiter);
    const obj: Record<string, string> = {};
    headers.forEach((h, idx) => {
      obj[h] = cells[idx] ?? "";
    });
    return obj;
  });
  return { headers, rows };
}

function parseJsonRecords(text: string): { headers: string[]; rows: Record<string, string>[] } {
  let items: unknown[] = [];
  const trimmed = text.trim();
  if (trimmed.startsWith("[")) {
    const parsed = JSON.parse(trimmed) as unknown;
    if (Array.isArray(parsed)) items = parsed;
  } else {
    items = trimmed
      .split(/\r?\n/)
      .filter(Boolean)
      .map((line) => JSON.parse(line) as unknown);
  }
  const records = items.filter((item): item is Record<string, unknown> => Boolean(item && typeof item === "object"));
  const headerSet = new Set<string>();
  records.forEach((rec) => Object.keys(rec).forEach((k) => headerSet.add(k)));
  const headers = Array.from(headerSet);
  const rows = records.slice(0, 100).map((rec) => {
    const row: Record<string, string> = {};
    headers.forEach((h) => {
      const val = rec[h];
      row[h] = val == null ? "" : String(val);
    });
    return row;
  });
  return { headers, rows };
}

function parseVcardRecords(text: string): { headers: string[]; rows: Record<string, string>[] } {
  const blocks = text.split(/BEGIN:VCARD/i).slice(1);
  const rows: Record<string, string>[] = [];
  for (const block of blocks) {
    const fn = block.match(/^FN[^:]*:(.+)$/im)?.[1]?.trim() ?? "";
    const email = block.match(/^EMAIL[^:]*:(.+)$/im)?.[1]?.trim() ?? "";
    const tel = block.match(/^TEL[^:]*:(.+)$/im)?.[1]?.trim() ?? "";
    const org = block.match(/^ORG[^:]*:(.+)$/im)?.[1]?.trim().replace(/;+$/, "") ?? "";
    if (fn || email || tel) {
      const [firstName = "", ...rest] = fn.split(/\s+/);
      rows.push({
        Email: email,
        "First Name": firstName,
        "Last Name": rest.join(" "),
        Company: org,
        Phone: tel,
      });
    }
  }
  return { headers: ["Email", "First Name", "Last Name", "Company", "Phone"], rows };
}

function defaultSampleRowsForDocument(filename: string): { headers: string[]; rows: Record<string, string>[] } {
  const headers = ["Email", "First Name", "Last Name", "Clinic", "Phone", "Referral Source"];
  const rows = [
    {
      Email: "priya.nair@cardiacsleep.example",
      "First Name": "Priya",
      "Last Name": "Nair",
      Clinic: "Cardiac & Sleep Diagnostics",
      Phone: "+1-555-0142",
      "Referral Source": filename,
    },
    {
      Email: "daniel.kim@pacificdme.example",
      "First Name": "Daniel",
      "Last Name": "Kim",
      Clinic: "Pacific Respiratory Care",
      Phone: "+1-555-0188",
      "Referral Source": filename,
    },
    {
      Email: "marcus.chen@sleepcare.example",
      "First Name": "Marcus",
      "Last Name": "Chen",
      Clinic: "SleepCare Partners",
      Phone: "+1-555-0194",
      "Referral Source": filename,
    },
    {
      Email: "optout@medcenter.example",
      "First Name": "Jordan",
      "Last Name": "Lee",
      Clinic: "MedCenter DME",
      Phone: "+1-555-0115",
      "Referral Source": filename,
    },
  ];
  return { headers, rows };
}

function summarizeRows(rows: ImportRowModel[]): Record<string, number> {
  const counts: Record<string, number> = {
    new: 0,
    enrich: 0,
    update: 0,
    potential_conflict: 0,
    duplicate: 0,
    stopped: 0,
    invalid: 0,
    skipped: 0,
    uncertain_ocr: 0,
    applied: 0,
    failed: 0,
  };
  for (const r of rows) {
    counts[r.classification] = (counts[r.classification] ?? 0) + 1;
    if (r.extraction_uncertainties.length > 0) counts.uncertain_ocr = (counts.uncertain_ocr ?? 0) + 1;
    if (r.apply_status === "applied") counts.applied = (counts.applied ?? 0) + 1;
    if (r.apply_status === "failed") counts.failed = (counts.failed ?? 0) + 1;
  }
  return counts;
}

function buildRowsFromParsed(
  fileId: string,
  sheetName: string,
  rawRows: Record<string, string>[],
  columnTargets: Record<string, string>,
  isScanOrPdf: boolean,
): ImportRowModel[] {
  return rawRows.map((raw, idx) => {
    const normalized: Record<string, string> = {};
    for (const [header, val] of Object.entries(raw)) {
      const target = columnTargets[header];
      if (target) normalized[target] = val;
    }
    const email = (normalized.email ?? "").toLowerCase();
    let classification = "new";
    let matchedId = "";
    let matchMethod = "";
    let matchConfidence: number | null = null;
    const validationErrors: ImportRowModel["validation_errors"] = [];

    if (email.includes("optout") || email.includes("unsub")) {
      classification = "stopped";
      matchedId = "lead-stopped-9";
      matchMethod = "email";
      matchConfidence = 1;
    } else if (email.includes("sleepcare") || idx === 1) {
      classification = idx === 2 ? "potential_conflict" : "enrich";
      matchedId = `lead-match-${idx + 1}`;
      matchMethod = "email";
      matchConfidence = idx === 2 ? 0.84 : 0.98;
    } else if (email && !email.includes("@")) {
      classification = "invalid";
      validationErrors.push({ field: "email", code: "invalid_email", message: "Invalid email format" });
    }

    const uncertainties: ImportRowModel["extraction_uncertainties"] =
      idx === 0 && isScanOrPdf
        ? [
            {
              field: "phone",
              confidence: 0.74,
              quote: normalized.phone || raw.Phone || "+1-555-0142",
              page: 1,
              reason: "Low OCR confidence on scanned header row",
            },
          ]
        : [];

    const identityKeys: Record<string, string> = email ? { email } : {};

    return {
      id: nextId("row"),
      file_id: fileId,
      sheet_name: sheetName,
      row_index: idx + 1,
      raw_payload: raw,
      normalized_payload: normalized,
      identity_keys: identityKeys,
      classification,
      matched_record_id: matchedId,
      match_method: matchMethod,
      match_confidence: matchConfidence,
      validation_errors: validationErrors,
      extraction_uncertainties: uncertainties,
      user_resolution: { action: "", target_record_id: matchedId, field_overrides: {} },
      apply_status: "pending",
      apply_error: "",
    };
  });
}

const DEMO_SAM_OVERVIEW: OverviewResponse = {
  hired: true,
  hired_at: "2026-12-01T10:00:00Z",
  paid: true,
  can_manage: true,
  settings: {
    agent_name: "Sam",
    business_name: "Demo DME",
    from_name: "Demo DME Intake",
    reply_to: "sam@demodme.example",
    mailing_address: "100 Medical Pkwy, Austin, TX 78701",
    time_zone: "America/Chicago",
    mode: "manual",
    test_mode: false,
    test_address: "",
    follow_up_gap_days: 3,
    max_touches: 3,
    daily_cap: 50,
    window_start: "08:30",
    window_end: "17:00",
    running: false,
    track_opens: true,
    summary: "weekly",
    signature: "Best,\nSam",
    booking_url: "",
    append_booking: false,
    hot_on: ["interested", "call_request"],
    notify_emails: [],
    report_emails: [],
    weekly_report: true,
    send_days: [0, 1, 2, 3, 4],
  },
  checklist: {
    items: [
      { key: "business", title: "Business details", detail: "Saved", state: "done" },
      { key: "leads", title: "Import leads", detail: "Ready", state: "done" },
      { key: "email", title: "First email", detail: "Saved", state: "done" },
      { key: "mailbox", title: "Sending mailbox", detail: "Connected", state: "done" },
    ],
    done: 4,
    total: 4,
    ready: true,
  },
  active_leads: 24,
  stopped_leads: 2,
  template_saved: true,
  time_zones: ["America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "UTC"],
};

export const importingMockHandlers = [
  // Sam overview + supporting lists so `/app/sam?tab=leads` and `/app/imports` work seamlessly
  http.get("*/api/v1/tenants/:tenantId/sales-agent", () => HttpResponse.json(DEMO_SAM_OVERVIEW)),
  http.get("*/api/v1/tenants/:tenantId/sales-agent/groups", () =>
    HttpResponse.json({
      items: [
        { id: "grp-referrals", name: "Q4 Clinic Referrals", size: 12, template_id: null },
        { id: "grp-pulmonary", name: "Pulmonary Practices", size: 8, template_id: null },
      ],
    }),
  ),
  http.get("*/api/v1/tenants/:tenantId/sales-agent/leads", () =>
    HttpResponse.json({
      items: [
        {
          id: "lead-existing-1",
          email: "marcus.chen@sleepcare.example",
          first_name: "Marcus",
          last_name: "Chen",
          company: "SleepCare Partners",
          status: "active",
          source: "Q4 DME Referral Roster",
          created_at: "2026-12-10T12:00:00Z",
          title: "Clinic Director",
          phone: "+1-555-0194",
          website: "",
          city: "Austin",
          industry: "DME / Sleep",
          notes: "",
          guessed: [],
          template_id: null,
          group_ids: ["grp-referrals"],
          shared_inbox: false,
        },
      ],
      total: 1,
    }),
  ),
  http.get("*/api/v1/tenants/:tenantId/sales-agent/email", () =>
    HttpResponse.json({ items: [], total: 0 }),
  ),

  // Universal Importing API
  http.get("*/api/v1/tenants/:tenantId/imports/targets/:entityType/fields", ({ params }) =>
    HttpResponse.json({
      entity_type: String(params.entityType),
      standard_fields: STANDARD_FIELDS,
      custom_fields: CUSTOM_FIELDS,
    }),
  ),

  http.get("*/api/v1/tenants/:tenantId/imports/profiles", () =>
    HttpResponse.json({ profiles: SEED_PROFILES }),
  ),

  http.get("*/api/v1/tenants/:tenantId/imports/jobs", () =>
    HttpResponse.json({
      jobs: Array.from(jobStore.values()).map((s) => s.job),
    }),
  ),

  http.post("*/api/v1/tenants/:tenantId/imports/jobs", async ({ request }) => {
    const body = (await request.json()) as {
      entity_type?: string;
      target_scope_id?: string;
      origin?: string;
      source_name?: string;
      conflict_policy?: string;
      allow_blank_overwrite?: boolean;
      options?: Record<string, unknown>;
    };
    const id = nextId("job");
    const job: ImportJobModel = {
      id,
      entity_type: body.entity_type || "outreach.lead",
      target_scope_id: body.target_scope_id || "",
      origin: body.origin || "wizard",
      source_name: body.source_name || "",
      status: "uploading",
      conflict_policy: body.conflict_policy || "enrich_missing",
      allow_blank_overwrite: Boolean(body.allow_blank_overwrite),
      options: (body.options ?? {}) as ImportJobModel["options"],
      mapping_config: {},
      summary_counts: {},
      mapping_profile_id: null,
      cancel_requested: false,
      error_message: "",
      concurrency_token: nextId("tok"),
      created_by: "00000000-0000-4000-8000-000000000001",
      created_at: new Date().toISOString(),
      started_at: null,
      completed_at: null,
      retention_expires_at: null,
    };
    jobStore.set(id, {
      job,
      files: [],
      rows: [],
      changes: [],
      parsedHeaders: [],
      parsedRows: [],
    });
    return HttpResponse.json(job, { status: 201 });
  }),

  http.get("*/api/v1/tenants/:tenantId/imports/jobs/:jobId", ({ params }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });
    return HttpResponse.json(state.job);
  }),

  http.post("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/files", async ({ params, request }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });
    const body = (await request.json()) as {
      filename: string;
      content_base64: string;
      mime_type?: string;
    };
    let parsed = { headers: [] as string[], rows: [] as Record<string, string>[] };
    const lower = body.filename.toLowerCase();
    try {
      const decoded = decodeUtf8Base64(body.content_base64);
      if (lower.endsWith(".csv") || lower.endsWith(".tsv") || lower.endsWith(".tab") || lower.endsWith(".txt")) {
        parsed = parseDelimitedText(decoded);
      } else if (lower.endsWith(".json") || lower.endsWith(".jsonl") || lower.endsWith(".ndjson")) {
        parsed = parseJsonRecords(decoded);
      } else if (lower.endsWith(".vcf")) {
        parsed = parseVcardRecords(decoded);
      }
    } catch {
      parsed = defaultSampleRowsForDocument(body.filename);
    }
    if (parsed.headers.length === 0 || parsed.rows.length === 0) {
      parsed = defaultSampleRowsForDocument(body.filename);
    }

    if (!state.job.source_name) {
      state.job = { ...state.job, source_name: body.filename };
    }
    const headerSet = new Set([...state.parsedHeaders, ...parsed.headers]);
    state.parsedHeaders = Array.from(headerSet);
    state.parsedRows = [...state.parsedRows, ...parsed.rows];
    const fileModel: ImportFileModel = {
      id: nextId("file"),
      original_filename: body.filename,
      mime_type: body.mime_type || "application/octet-stream",
      file_sha256: `${Math.random().toString(16).slice(2, 14)}a9c8e1b0`,
      size_bytes: Math.max(512, Math.round((body.content_base64.length * 3) / 4)),
      av_scan_status: "clean",
      detected_encoding: "utf-8",
      sheet_metadata: [
        {
          name: lower.endsWith(".pdf") ? "Page 1 Table" : "Sheet1",
          row_count: parsed.rows.length,
          column_count: parsed.headers.length,
          headers: parsed.headers,
          selected: true,
        },
      ],
      created_at: new Date().toISOString(),
    };
    state.files.push(fileModel);
    return HttpResponse.json(fileModel, { status: 201 });
  }),

  http.post("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/files/raw", async ({ params, request }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });
    const url = new URL(request.url);
    const filename = url.searchParams.get("filename") || "uploaded_document.pdf";
    const parsed = defaultSampleRowsForDocument(filename);
    state.parsedHeaders = parsed.headers;
    state.parsedRows = parsed.rows;
    const buf = await request.arrayBuffer();
    const fileModel: ImportFileModel = {
      id: nextId("file"),
      original_filename: filename,
      mime_type: request.headers.get("content-type") || "application/octet-stream",
      file_sha256: `${Math.random().toString(16).slice(2, 14)}f3e0b2d1`,
      size_bytes: buf.byteLength || 1024,
      av_scan_status: "clean",
      detected_encoding: "utf-8",
      sheet_metadata: [
        {
          name: "Document Extract",
          row_count: parsed.rows.length,
          column_count: parsed.headers.length,
          headers: parsed.headers,
          selected: true,
        },
      ],
      created_at: new Date().toISOString(),
    };
    state.files.push(fileModel);
    return HttpResponse.json(fileModel, { status: 201 });
  }),

  http.get("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/files", ({ params }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ files: [] });
    return HttpResponse.json({ files: state.files });
  }),

  http.post("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/analyze", ({ params }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });

    const headers = state.parsedHeaders.length > 0 ? state.parsedHeaders : ["Email", "First Name", "Clinic"];
    const columnTargets: Record<string, string> = {};
    const columns: Record<string, unknown>[] = [];
    const proposedCustomFields: Record<string, unknown>[] = [];

    headers.forEach((h, idx) => {
      const match = HEADER_TO_FIELD[h.trim().toLowerCase()];
      if (match) {
        columnTargets[h] = match.target;
        columns.push({
          column_index: idx,
          source_header: h,
          target_field: match.target,
          confidence: match.confidence,
          method: match.method,
        });
      } else {
        const key = h
          .trim()
          .toLowerCase()
          .replace(/[^a-z0-9]+/g, "_")
          .replace(/^_|_$/g, "") || `col_${idx + 1}`;
        const targetField = `custom.${key}`;
        columnTargets[h] = targetField;
        columns.push({
          column_index: idx,
          source_header: h,
          target_field: targetField,
          confidence: 0.78,
          method: "custom",
          reason: "New column detected — proposed as tenant custom field",
        });
        proposedCustomFields.push({
          field_key: key,
          display_label: h,
          data_type: "text",
          source_header: h,
          sample_values: state.parsedRows.slice(0, 3).map((r) => r[h] || "").filter(Boolean),
          approved: true,
          remap_to: "",
        });
      }
    });

    const firstFile = state.files[0];
    const isScanOrPdf = Boolean(
      firstFile && /\.(pdf|png|jpg|jpeg|webp|tiff|tif|docx|xlsx)$/i.test(firstFile.original_filename),
    );
    state.rows = buildRowsFromParsed(
      firstFile?.id ?? "file-1",
      firstFile?.sheet_metadata[0]?.name ?? "Sheet1",
      state.parsedRows,
      columnTargets,
      isScanOrPdf,
    );
    state.job = {
      ...state.job,
      status: "ready_for_review",
      started_at: new Date().toISOString(),
      mapping_config: {
        columns,
        proposed_custom_fields: proposedCustomFields,
      } as ImportJobModel["mapping_config"],
      summary_counts: summarizeRows(state.rows),
      concurrency_token: nextId("tok"),
    };
    return HttpResponse.json(state.job);
  }),

  http.get("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/rows", ({ params, request }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ rows: [], total: 0 });
    const url = new URL(request.url);
    const classification = url.searchParams.get("classification") || "";
    const uncertainOnly = url.searchParams.get("uncertain_only") === "true";
    let filtered = state.rows;
    if (classification) {
      filtered = filtered.filter((r) => r.classification === classification);
    }
    if (uncertainOnly) {
      filtered = filtered.filter((r) => r.extraction_uncertainties.length > 0);
    }
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const limit = Number(url.searchParams.get("limit") ?? 100);
    return HttpResponse.json({ rows: filtered.slice(offset, offset + limit), total: filtered.length });
  }),

  http.patch("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/mapping", async ({ params, request }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });
    const body = (await request.json()) as UpdateMappingBody;
    const targets = (body.column_targets ?? {}) as Record<string, string>;
    const existingCols = ((state.job.mapping_config?.columns ?? []) as Record<string, unknown>[]).map((col) => {
      const src = String(col.source_header ?? "");
      return src in targets ? { ...col, target_field: targets[src], method: "manual" } : col;
    });
    state.rows = state.rows.map((row) => {
      const nextNorm: Record<string, string> = {};
      for (const [hdr, val] of Object.entries(row.raw_payload)) {
        const tgt = targets[hdr];
        if (tgt) nextNorm[tgt] = String(val ?? "");
      }
      return { ...row, normalized_payload: nextNorm };
    });
    state.job = {
      ...state.job,
      conflict_policy: body.conflict_policy || state.job.conflict_policy,
      allow_blank_overwrite: body.allow_blank_overwrite ?? state.job.allow_blank_overwrite,
      mapping_config: {
        ...state.job.mapping_config,
        columns: existingCols,
      } as ImportJobModel["mapping_config"],
      summary_counts: summarizeRows(state.rows),
      concurrency_token: nextId("tok"),
    };
    return HttpResponse.json(state.job);
  }),

  http.patch("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/rows/:rowId", async ({ params, request }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });
    const body = (await request.json()) as UpdateRowBody;
    let updated: ImportRowModel | null = null;
    state.rows = state.rows.map((row) => {
      if (row.id !== String(params.rowId)) return row;
      updated = {
        ...row,
        normalized_payload: body.field_edits
          ? { ...row.normalized_payload, ...(body.field_edits as Record<string, string>) }
          : row.normalized_payload,
        user_resolution: body.resolution_action !== undefined
          ? { ...row.user_resolution, action: body.resolution_action || "" }
          : row.user_resolution,
        classification:
          body.resolution_action === "skip"
            ? "skipped"
            : body.resolution_action === "create_new"
              ? "new"
              : body.resolution_action === "merge"
                ? "update"
                : row.classification,
      };
      return updated;
    });
    state.job = {
      ...state.job,
      summary_counts: summarizeRows(state.rows),
    };
    return HttpResponse.json(updated);
  }),

  http.post("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/confirm", ({ params }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });
    const now = new Date().toISOString();
    const newChanges: ImportChangeModel[] = [];
    state.rows = state.rows.map((row) => {
      if (["stopped", "skipped", "invalid", "duplicate"].includes(row.classification)) {
        return { ...row, apply_status: "skipped" };
      }
      const recordId = row.matched_record_id || nextId("lead");
      newChanges.push({
        id: nextId("chg"),
        import_row_id: row.id,
        entity_type: state.job.entity_type,
        record_id: recordId,
        operation: row.matched_record_id ? "update" : "create",
        before_snapshot: row.matched_record_id ? { email: row.normalized_payload.email ?? "" } : {},
        after_snapshot: { ...row.normalized_payload },
        changed_fields: Object.keys(row.normalized_payload),
        rolled_back_at: null,
        rollback_status: "applied",
        rollback_note: "",
        created_at: now,
      });
      return { ...row, apply_status: "applied" };
    });
    state.changes = newChanges;
    state.job = {
      ...state.job,
      status: "completed",
      completed_at: now,
      summary_counts: summarizeRows(state.rows),
      concurrency_token: nextId("tok"),
    };
    return HttpResponse.json(state.job);
  }),

  http.get("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/changes", ({ params }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ changes: [] });
    return HttpResponse.json({ changes: state.changes });
  }),

  http.post("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/rollback", async ({ params, request }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });
    const body = (await request.json()) as { dry_run?: boolean };
    const dryRun = Boolean(body.dry_run);
    const revertable = state.changes.filter((c) => c.rollback_status !== "reverted");
    if (!dryRun) {
      const now = new Date().toISOString();
      state.changes = state.changes.map((c) => ({
        ...c,
        rollback_status: "reverted",
        rolled_back_at: now,
        rollback_note: "Reverted cleanly (no post-import edits detected)",
      }));
      state.job = {
        ...state.job,
        status: "rolled_back",
        concurrency_token: nextId("tok"),
      };
    }
    const resp: RollbackResponse = {
      job_id: state.job.id,
      dry_run: dryRun,
      reverted: revertable.length,
      skipped_conflict: 0,
      partial_conflict: 0,
      outcomes: revertable.map((c) => ({
        change_id: c.id,
        status: dryRun ? "eligible" : "reverted",
        note: dryRun ? "Ready for safe rollback" : "Reverted cleanly",
      })),
    };
    return HttpResponse.json(resp);
  }),

  http.post("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/cancel", ({ params }) => {
    const state = jobStore.get(String(params.jobId));
    if (!state) return HttpResponse.json({ detail: "Job not found" }, { status: 404 });
    state.job = { ...state.job, status: "cancelled", cancel_requested: true };
    return HttpResponse.json(state.job);
  }),

  http.get("*/api/v1/tenants/:tenantId/imports/jobs/:jobId/rejected.csv", () =>
    new HttpResponse("row_index,reason\n1,Sample rejected row\n", {
      headers: { "Content-Type": "text/csv", "Content-Disposition": 'attachment; filename="rejected.csv"' },
    }),
  ),
];
