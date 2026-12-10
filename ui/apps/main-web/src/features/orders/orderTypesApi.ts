import { ApiError, apiCall } from "../../lib/api";
import { guarded } from "../../lib/access";

/**
 * The order type setup, CMN and prescription draft calls. Hand-written with local types
 * until the contract is regenerated. Changing the setup needs `orders.types.change`.
 */

const base = (tenantId: string) => `/tenants/${tenantId}/orders`;
const ICD = (tenantId: string) => `/tenants/${tenantId}/reference/icd`;

export const TYPES_CHANGE_TEXT = "Setting up order types, CMN question sets and automatic status moves";

const see = <T>(what: string, call: () => Promise<T>) => guarded("orders.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("orders.change", what, call);
const medicalSee = <T>(what: string, call: () => Promise<T>) => guarded("orders.medical.see", what, call);
const medicalChange = <T>(what: string, call: () => Promise<T>) => guarded("orders.medical.change", what, call);

/** A setup change. Its permission is new: a refusal names it in plain words. */
async function setup<T>(what: string, call: () => Promise<T>): Promise<T> {
  try {
    return await call();
  } catch (caught: unknown) {
    if (caught instanceof ApiError && caught.status === 403 && caught.code === "permission_denied") {
      throw new ApiError(
        403,
        "permission_denied",
        `You do not have access to ${what}. Ask an owner or admin for "${TYPES_CHANGE_TEXT}" (orders.types.change).`,
        caught.correlationId ? { correlationId: caught.correlationId } : {},
      );
    }
    throw caught;
  }
}

const get = <T>(path: string) => apiCall<T>(path);
const put = <T>(path: string, body: unknown) => apiCall<T>(path, { method: "PUT", body });
const post = <T>(path: string, body: unknown = {}) => apiCall<T>(path, { method: "POST", body });
const del = <T>(path: string) => apiCall<T>(path, { method: "DELETE" });

// ---- order types ---------------------------------------------------------------------------

export interface TypePackage {
  weight_grams: number;
  length_mm: number;
  width_mm: number;
  height_mm: number;
}

export interface OrderType {
  code: string;
  label: string;
  active: boolean;
  description: string;
  position: number;
  parent_code: string;
  sub_types: string[];
  delivery_type: string;
  delivery_label: string;
  diagnosis_rule: string;
  packages: TypePackage[];
  ship_signature: string;
  approval_required: boolean;
  updated_at: string | null;
}

export interface OrderTypeInput {
  description: string;
  position: number;
  parent_code: string;
  delivery_type: string;
  diagnosis_rule: string;
  packages: TypePackage[];
  ship_signature: string;
  approval_required: boolean | null;
}

export const DELIVERY_TYPES = [
  { value: "courier", label: "Our own delivery" },
  { value: "shipment", label: "Shipped by a carrier" },
  { value: "pickup", label: "Picked up by the contact" },
  { value: "other", label: "Other" },
];

export const DIAGNOSIS_RULES = [
  { value: "any", label: "Any diagnosis" },
  { value: "warn", label: "Warn when a diagnosis is not on the list" },
  { value: "limit", label: "Only diagnoses on the list" },
];

export const SIGNATURES = [
  { value: "any", label: "Signature" },
  { value: "adult", label: "Adult signature" },
];

export const fetchOrderTypes = (tenantId: string) =>
  see("the order types", () => get<{ types: OrderType[] }>(`${base(tenantId)}/types`)).then((found) => found.types);

export const saveOrderType = (tenantId: string, code: string, input: OrderTypeInput) =>
  setup("changing the order types", () => put<OrderType>(`${base(tenantId)}/types/${encodeURIComponent(code)}`, input));

export const cloneOrderType = (tenantId: string, code: string, newCode: string, label: string) =>
  setup("adding order types", () => post<OrderType>(`${base(tenantId)}/types/${encodeURIComponent(code)}/clone`, { code: newCode, label }));

/** An AI employee's qualification rules for a type (the old "AI Config" tab). */
export interface AiConfig {
  id: string | null;
  name: string;
  kind: string;
  minimum_percent: number;
  rule_url: string;
  active: boolean;
  created_at?: string | null;
  created_by?: string | null;
  updated_at?: string | null;
}

/** The old order type screen's setup of a type (t_0086). Tags and the bucket type are codes
 *  of the orders lists `order_tag` and `order_bucket_type`; the bucket is a desk bucket. */
export interface TypeSetup {
  tags: string[];
  legacy_id: string;
  skip_billing_validation: boolean;
  skip_insurance_claim: boolean;
  resupply_enabled: boolean;
  appointment_minutes: number | null;
  declared_value_cents: number;
  pap_enabled: boolean;
  ft_validation: boolean;
  bucket_type: string;
  bucket_id: string | null;
  compliance_days: number | null;
  ai_configs: AiConfig[];
  updated_at?: string | null;
  updated_by?: string | null;
}

export const EMPTY_SETUP: TypeSetup = {
  tags: [],
  legacy_id: "",
  skip_billing_validation: false,
  skip_insurance_claim: false,
  resupply_enabled: false,
  appointment_minutes: null,
  declared_value_cents: 0,
  pap_enabled: false,
  ft_validation: false,
  bucket_type: "",
  bucket_id: null,
  compliance_days: null,
  ai_configs: [],
};

export const fetchTypeSetup = (tenantId: string, code: string) =>
  see("the order type's setup", () => get<TypeSetup>(`${base(tenantId)}/types/${encodeURIComponent(code)}/setup`));

export const saveTypeSetup = (tenantId: string, code: string, value: TypeSetup) => {
  const body = { ...value };
  delete body.updated_at;
  delete body.updated_by;
  return setup("changing the order types", () => put<TypeSetup>(`${base(tenantId)}/types/${encodeURIComponent(code)}/setup`, body));
};

export interface TypeLine {
  code: string;
  quantity: number;
  branch_id: string | null;
  price_type: string;
  modifiers: string[];
  /** The old screen's product default columns (t_0086). Minutes; null: not set. */
  setup_minutes?: number | null;
  pickup_minutes?: number | null;
  exchange_minutes?: number | null;
  vendor_product_id?: string;
  /** The primary item: one line per branch at most. */
  main?: boolean;
  /** The line the CMN or prescription is made out for by default. */
  paper_default?: boolean;
}

export const fetchTypeLines = (tenantId: string, code: string) =>
  see("the order type's default lines", () => get<{ lines: TypeLine[] }>(`${base(tenantId)}/types/${encodeURIComponent(code)}/lines`)).then((found) => found.lines);

export const saveTypeLines = (tenantId: string, code: string, lines: TypeLine[]) =>
  setup("changing the order types", () => put<{ lines: TypeLine[] }>(`${base(tenantId)}/types/${encodeURIComponent(code)}/lines`, { lines })).then((found) => found.lines);

export interface TypeDiagnoses {
  codes: string[];
  rule: string;
}

export const fetchTypeDiagnoses = (tenantId: string, code: string) =>
  see("the order type's diagnoses", () => get<TypeDiagnoses>(`${base(tenantId)}/types/${encodeURIComponent(code)}/diagnoses`));

export const saveTypeDiagnoses = (tenantId: string, code: string, codes: string[]) =>
  setup("changing the order types", () => put<TypeDiagnoses>(`${base(tenantId)}/types/${encodeURIComponent(code)}/diagnoses`, { codes }));

export interface TypeTemplate {
  id: string;
  order_type: string;
  title: string;
  document_id: string;
  document_kind: string;
  active: boolean;
  created_at: string | null;
}

export const fetchTypeTemplates = (tenantId: string, code: string) =>
  see("the order type's templates", () => get<{ templates: TypeTemplate[] }>(`${base(tenantId)}/types/${encodeURIComponent(code)}/templates`)).then((found) => found.templates);

export const addTypeTemplate = (tenantId: string, code: string, title: string, documentKind: string, data: string) =>
  setup("changing the order types", () =>
    post<TypeTemplate>(`${base(tenantId)}/types/${encodeURIComponent(code)}/templates`, { title, document_kind: documentKind, data }),
  );

export const setTypeTemplateActive = (tenantId: string, id: string, active: boolean) =>
  setup("changing the order types", () => put<TypeTemplate>(`${base(tenantId)}/types/templates/${id}`, { active }));

export interface TypeMessage {
  event: string;
  event_label: string;
  template_key: string;
  auto_send: boolean;
}

export interface Named {
  key: string;
  label: string;
}

export interface TypeMessages {
  messages: TypeMessage[];
  templates: Named[];
  events: Named[];
}

export const fetchTypeMessages = (tenantId: string, code: string) =>
  see("the order type's messages", () => get<TypeMessages>(`${base(tenantId)}/types/${encodeURIComponent(code)}/messages`));

export const saveTypeMessages = (tenantId: string, code: string, messages: Omit<TypeMessage, "event_label">[]) =>
  setup("changing the order types", () => put<TypeMessages>(`${base(tenantId)}/types/${encodeURIComponent(code)}/messages`, { messages }));

export interface TypeCode {
  system: string;
  outside_code: string;
  order_type: string;
}

export const fetchTypeCodes = (tenantId: string) =>
  see("the order types' outside codes", () => get<{ codes: TypeCode[] }>(`${base(tenantId)}/types/codes`)).then((found) => found.codes);

export const saveTypeCodes = (tenantId: string, code: string, codes: Omit<TypeCode, "order_type">[]) =>
  setup("changing the order types", () => put<{ codes: TypeCode[] }>(`${base(tenantId)}/types/${encodeURIComponent(code)}/codes`, { codes })).then((found) => found.codes);

export interface DeviceField {
  key: string;
  label: string;
  kind: string;
  unit: string;
  choices: string[];
  active: boolean;
  /** What a new order's setting starts as (t_0086). */
  default_value?: string;
  /** The order's device settings are not saved without it. */
  required_on_save?: boolean;
  required_on_sign?: boolean;
}

export const FIELD_KINDS = [
  { value: "text", label: "Text" },
  { value: "number", label: "Number" },
  { value: "choice", label: "A choice" },
  { value: "yes_no", label: "Yes or no" },
];

export const fetchDeviceFields = (tenantId: string, code: string) =>
  see("the order type's device settings", () => get<{ fields: DeviceField[] }>(`${base(tenantId)}/types/${encodeURIComponent(code)}/device-fields`)).then((found) => found.fields);

export const saveDeviceFields = (tenantId: string, code: string, fields: DeviceField[]) =>
  setup("changing the order types", () => put<{ fields: DeviceField[] }>(`${base(tenantId)}/types/${encodeURIComponent(code)}/device-fields`, { fields })).then((found) => found.fields);

// ---- automatic moves --------------------------------------------------------------------

export interface AutoMove {
  id: string;
  order_type: string;
  from_status: string;
  to_status: string;
  checks: string[];
  note: string;
  active: boolean;
  updated_at: string | null;
}

export const fetchAutoMoves = (tenantId: string) =>
  see("the automatic moves", () => get<{ moves: AutoMove[] }>(`${base(tenantId)}/auto-moves`)).then((found) => found.moves);

export const saveAutoMove = (tenantId: string, move: AutoMove) =>
  setup("changing the automatic moves", () =>
    put<AutoMove>(`${base(tenantId)}/auto-moves/${move.id}`, {
      order_type: move.order_type,
      from_status: move.from_status,
      to_status: move.to_status,
      checks: move.checks,
      note: move.note,
      active: move.active,
    }),
  );

export const removeAutoMove = (tenantId: string, id: string) =>
  setup("changing the automatic moves", () => del<{ moves: AutoMove[] }>(`${base(tenantId)}/auto-moves/${id}`)).then((found) => found.moves);

export const runAutoMoves = (tenantId: string) =>
  setup("running the automatic moves", () => post<{ looked_at: number; moved: number }>(`${base(tenantId)}/auto-moves/run`));

// ---- ICD lookup -----------------------------------------------------------------------------

export interface IcdCode {
  code: string;
  description: string;
  billable: boolean;
}

export const searchIcd = (tenantId: string, q: string) =>
  apiCall<{ codes: IcdCode[]; loaded: number }>(`${ICD(tenantId)}?q=${encodeURIComponent(q)}&limit=20`);

export const loadIcdFile = (tenantId: string, data: string, source: string) =>
  apiCall<{ kept: number }>(`${ICD(tenantId)}/load`, { method: "POST", body: { data, source } });

// ---- question sets ------------------------------------------------------------------------

export interface Question {
  key: string;
  text: string;
  kind: string;
  choices: string[];
  section: string;
}

export interface QuestionSet {
  key: string;
  title: string;
  questions: Question[];
  paper_kind: string;
  built_in: boolean;
  active: boolean;
  updated_at: string | null;
}

export const ANSWER_KINDS = [
  { value: "text", label: "Text" },
  { value: "number", label: "Number" },
  { value: "yes_no", label: "Yes or no" },
  { value: "choice", label: "A choice" },
  { value: "date", label: "Date" },
];

export const fetchQuestionSets = (tenantId: string) =>
  see("the question sets", () => get<{ sets: QuestionSet[] }>(`${base(tenantId)}/question-sets`)).then((found) => found.sets);

export const saveQuestionSet = (tenantId: string, set: QuestionSet) =>
  setup("changing the question sets", () =>
    put<QuestionSet>(`${base(tenantId)}/question-sets/${encodeURIComponent(set.key)}`, {
      title: set.title,
      questions: set.questions,
      paper_kind: set.paper_kind,
      active: set.active,
    }),
  );

export const removeQuestionSet = (tenantId: string, key: string) =>
  setup("changing the question sets", () => del<{ sets: QuestionSet[] }>(`${base(tenantId)}/question-sets/${encodeURIComponent(key)}`)).then((found) => found.sets);

// ---- on an order ------------------------------------------------------------------------------

export const fetchOrderTypeTemplates = (tenantId: string, orderId: string) =>
  see("this order's templates", () => get<{ templates: TypeTemplate[] }>(`${base(tenantId)}/${orderId}/type-templates`)).then((found) => found.templates);

export const printOrderTypeTemplate = (tenantId: string, orderId: string, templateId: string) =>
  change("printing this order's templates", () => post<{ document_id: string }>(`${base(tenantId)}/${orderId}/type-templates/${templateId}/print`));

export const fetchOrderTypeMessages = (tenantId: string, orderId: string) =>
  see("this order's messages", () => get<TypeMessages>(`${base(tenantId)}/${orderId}/type-messages`));

export const sendOrderTypeMessage = (tenantId: string, orderId: string, event: string) =>
  change("sending this order's messages", () => post<{ status: string }>(`${base(tenantId)}/${orderId}/type-messages/${event}/send`));

export interface DeviceSettings {
  fields: DeviceField[];
  values: Record<string, string>;
  updated_at: string | null;
  updated_by: string | null;
}

export const fetchDeviceSettings = (tenantId: string, orderId: string) =>
  medicalSee("this order's device settings", () => get<DeviceSettings>(`${base(tenantId)}/${orderId}/device-settings`));

export const saveDeviceSettings = (tenantId: string, orderId: string, values: Record<string, string>) =>
  medicalChange("changing this order's device settings", () => put<DeviceSettings>(`${base(tenantId)}/${orderId}/device-settings`, { values }));

export interface PackageDefaults {
  packages: TypePackage[];
  ship_signature: string;
  delivery_type: string;
}

export const fetchPackageDefaults = (tenantId: string, orderId: string) =>
  see("this order's package defaults", () => get<PackageDefaults>(`${base(tenantId)}/${orderId}/package-defaults`));

// ---- CMN answers and shared papers -----------------------------------------------------------

export interface PaperAnswers {
  question_set: QuestionSet | null;
  answers: Record<string, string>;
  diagnoses: string[];
}

export const fetchPaperAnswers = (tenantId: string, orderId: string, paperId: string) =>
  medicalSee("this paper's answers", () => get<PaperAnswers>(`${base(tenantId)}/${orderId}/paperwork/${paperId}/answers`));

export const savePaperAnswers = (tenantId: string, orderId: string, paperId: string, questionSet: string, answers: Record<string, string>) =>
  medicalChange("changing this paper's answers", () =>
    put<PaperAnswers>(`${base(tenantId)}/${orderId}/paperwork/${paperId}/answers`, { question_set: questionSet, answers }),
  );

export const printPaper = (tenantId: string, orderId: string, paperId: string) =>
  medicalChange("printing this paper", () => post<{ document_id: string }>(`${base(tenantId)}/${orderId}/paperwork/${paperId}/print`));

export interface PaperLink {
  id: string;
  paper_id: string;
  order_id: string;
  order_number: string;
  item_id: string | null;
  linked_at: string;
  unlinked_at: string | null;
}

export const fetchPaperLinks = (tenantId: string, orderId: string, paperId: string) =>
  see("this paper's links", () => get<{ links: PaperLink[] }>(`${base(tenantId)}/${orderId}/paperwork/${paperId}/links`)).then((found) => found.links);

export const linkPaper = (tenantId: string, orderId: string, paperId: string, targetOrderId: string) =>
  change("sharing this paper", () => post<{ links: PaperLink[] }>(`${base(tenantId)}/${orderId}/paperwork/${paperId}/links`, { order_id: targetOrderId })).then((found) => found.links);

export const unlinkPaper = (tenantId: string, orderId: string, paperId: string, linkId: string) =>
  change("sharing this paper", () => del<{ links: PaperLink[] }>(`${base(tenantId)}/${orderId}/paperwork/${paperId}/links/${linkId}`)).then((found) => found.links);

export interface LinkedPaper {
  link_id: string;
  paper_id: string;
  from_order_id: string;
  from_order_number: string;
  kind: string;
  state: string;
  item_id: string | null;
  valid_until: string | null;
}

export const fetchLinkedPapers = (tenantId: string, orderId: string) =>
  see("papers shared with this order", () => get<{ papers: LinkedPaper[] }>(`${base(tenantId)}/${orderId}/linked-papers`)).then((found) => found.papers);

// ---- prescription drafts -------------------------------------------------------------------

export interface RxLine {
  item: string;
  directions: string;
  quantity: string;
  refills: number;
}

export interface RxBody {
  lines: RxLine[];
  diagnoses: string[];
  settings: string;
  length_of_need_months: number | null;
  notes: string;
}

export interface RxDraft {
  id: string;
  contact_id: string;
  order_id: string | null;
  status: string;
  body: RxBody;
  prescriber_name: string;
  prescriber_npi: string;
  document_id: string | null;
  handed_at: string | null;
  closed_at: string | null;
  close_note: string;
  created_at: string;
  updated_at: string;
}

export const RX_STATUS: Record<string, string> = { draft: "Draft", prescribed: "Prescribed", cancelled: "Cancelled" };

export const fetchRxDrafts = (tenantId: string, orderId: string) =>
  medicalSee("this order's prescription drafts", () => get<{ drafts: RxDraft[] }>(`${base(tenantId)}/rx-drafts?order_id=${orderId}`)).then((found) => found.drafts);

export const addRxDraft = (tenantId: string, contactId: string, orderId: string, body: RxBody, prescriberName: string, prescriberNpi: string) =>
  medicalChange("adding prescription drafts", () =>
    post<RxDraft>(`${base(tenantId)}/rx-drafts`, { contact_id: contactId, order_id: orderId, body, prescriber_name: prescriberName, prescriber_npi: prescriberNpi }),
  );

export const changeRxDraft = (tenantId: string, id: string, body: RxBody, prescriberName: string, prescriberNpi: string) =>
  medicalChange("changing prescription drafts", () =>
    put<RxDraft>(`${base(tenantId)}/rx-drafts/${id}`, { body, prescriber_name: prescriberName, prescriber_npi: prescriberNpi }),
  );

export const printRxDraft = (tenantId: string, id: string) => medicalChange("printing prescription drafts", () => post<RxDraft>(`${base(tenantId)}/rx-drafts/${id}/print`));

export const openPrescribing = (tenantId: string, id: string) =>
  medicalChange("opening e-prescribing", () => post<{ draft: RxDraft; vendor: string; url: string }>(`${base(tenantId)}/rx-drafts/${id}/open-prescribing`));

export const closeRxDraft = (tenantId: string, id: string, status: "prescribed" | "cancelled", note: string) =>
  medicalChange("closing prescription drafts", () => post<RxDraft>(`${base(tenantId)}/rx-drafts/${id}/close`, { status, note }));

// ---- type profiles, legacy statuses and imported drafts (t_0095) ---------------------------

/** How urgent, whether a service or equipment, the dates it is offered and the claim route of a
 *  type. An empty value means "not set": the type behaves as before. */
export interface TypeProfile {
  code: string;
  urgency: "" | "routine" | "urgent" | "stat";
  service_kind: "" | "equipment" | "service";
  service_kind_label: string;
  effective_from: string | null;
  effective_to: string | null;
  claim_route: string;
  claim_routes: string[];
  in_effect: boolean;
  updated_at: string | null;
}

export type TypeProfileInput = Pick<TypeProfile, "urgency" | "service_kind" | "effective_from" | "effective_to" | "claim_route">;

export const URGENCIES = [
  { value: "routine", label: "Routine" },
  { value: "urgent", label: "Urgent" },
  { value: "stat", label: "Same day (stat)" },
];

export const SERVICE_KINDS = [
  { value: "equipment", label: "Equipment" },
  { value: "service", label: "Service" },
];

export const CLAIM_ROUTE_LABEL: Record<string, string> = {
  clearinghouse: "Clearinghouse",
  portal: "Payer portal",
  paper_hcfa: "Paper HCFA",
  specialized_invoice: "Specialized invoice",
  manual_review: "Manual review",
};

export const profileInput = (profile: TypeProfile): TypeProfileInput => ({
  urgency: profile.urgency,
  service_kind: profile.service_kind,
  effective_from: profile.effective_from,
  effective_to: profile.effective_to,
  claim_route: profile.claim_route,
});

export const fetchTypeProfiles = (tenantId: string) =>
  see("the order type profiles", () => get<{ profiles: TypeProfile[] }>(`${base(tenantId)}/type-profiles`)).then((found) => found.profiles);

export const fetchTypeProfile = (tenantId: string, code: string) =>
  see("the order type profile", () => get<TypeProfile>(`${base(tenantId)}/types/${encodeURIComponent(code)}/profile`));

export const saveTypeProfile = (tenantId: string, code: string, input: TypeProfileInput) =>
  setup("changing the order types", () => put<TypeProfile>(`${base(tenantId)}/types/${encodeURIComponent(code)}/profile`, input));

/** A status written by the existing product, and the status it means here. */
export interface LegacyStatus {
  legacy_status: string;
  order_status: "" | "open" | "on_hold" | "done" | "cancelled";
  note: string;
  updated_at: string | null;
}

export type LegacyStatusInput = Pick<LegacyStatus, "legacy_status" | "order_status" | "note">;

export const fetchLegacyStatuses = (tenantId: string) =>
  see("the legacy status list", () => get<{ statuses: LegacyStatus[] }>(`${base(tenantId)}/legacy-statuses`)).then((found) => found.statuses);

export const saveLegacyStatus = (tenantId: string, input: LegacyStatusInput) =>
  setup("changing the legacy status list", () => put<LegacyStatus>(`${base(tenantId)}/legacy-statuses`, input));

/** An order type or AI configuration loaded from a file, kept as a draft until a person
 *  accepts it. Accepting never overwrites a type already set up. */
export interface TypeImport {
  id: string;
  kind: string;
  legacy_id: string;
  code: string;
  name: string;
  data: Record<string, unknown>;
  source: string;
  provenance: Record<string, unknown>;
  state: string;
  result: string;
  created_at: string;
  decided_at: string | null;
}

export const IMPORT_KIND_LABEL: Record<string, string> = {
  order_type: "Order type",
  ai_config: "AI configuration",
};

export const fetchTypeImports = (tenantId: string, state = "draft") =>
  see("the imported order types", () => get<{ imports: TypeImport[]; total: number }>(`${base(tenantId)}/type-imports?state=${encodeURIComponent(state)}`));

export const acceptTypeImport = (tenantId: string, id: string) =>
  setup("accepting imported order types", () => post<TypeImport>(`${base(tenantId)}/type-imports/${id}/accept`));

export const dismissTypeImport = (tenantId: string, id: string, reason: string) =>
  setup("dismissing imported order types", () => post<TypeImport>(`${base(tenantId)}/type-imports/${id}/dismiss`, { reason }));

/** A file as base64, for the JSON upload routes. */
export function fileData(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result ?? "");
      resolve(text.slice(text.indexOf(",") + 1));
    };
    reader.onerror = () => reject(new Error("the file could not be read"));
    reader.readAsDataURL(file);
  });
}
