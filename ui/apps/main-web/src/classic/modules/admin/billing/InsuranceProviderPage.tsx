import {
  removeBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdRemovePost,
  saveBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdPut,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";

import { fetchChecks } from "../../../../features/billing/api";
import { addPayer, savePayer, setPayerActive, type Payer, type PayerInput } from "../../../../features/coverage/api";
import {
  downloadDocument,
  fetchDocuments,
  readBase64,
  saveFile,
  setDocumentActive,
  UPLOAD_LIMIT,
  uploadDocument,
  type StoredDocument,
} from "../../../../features/documents/api";
import { mapPayer } from "../../../../features/eligibility/api";
import { ContextPanel } from "../../../../features/intelligence";
import { useBranches, useWho } from "../../../../features/records/people";
import { addDraft, approveRuleSet, fetchRuleSets, saveDraft, type RuleSet } from "../../../../features/rules/api";
import { fetchDefinitions } from "../../../../features/workflows/api";
import {
  Card,
  Checkbox,
  DataGrid,
  Dialog,
  FileUpload,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useConfirm,
  type GridColumn,
  type Option,
} from "../../../components";
import "../admin.css";
import { ADMIN_CRUMBS, formatDateTime, useAdminAction, useTenantId } from "../shared";
import { fetchPayerHistory, listLabel, listOptions, useOwnerLists, type Change, type PayerDetails } from "./api";
import { usePayers, useSchedules } from "./common";
import { PROVIDER_BASE, payerInput, usePayerForms } from "./InsuranceProviderListPage";
import { PayerPlansTab } from "./PayerPlansTab";

const EMPTY: PayerInput = {
  name: "",
  aliases: [],
  route: "",
  medicare: false,
  phone: "",
  fax: "",
  claims_address: "",
  website: "",
  notes: "",
  auth_fax: "",
  appeal_days: 0,
  states: [],
  member_prefixes: [],
  branch_ids: [],
  route_ids: {},
  eligibility_identity: {},
  member_id_formats: [],
};

const CLAIM_FORMS = [
  { value: "cms1500", label: "CMS-1500" },
  { value: "ub04", label: "UB-04" },
];

/** Where a payer's own documents and its PAR documents are kept. */
const DOCUMENT_OWNER = "coverage_payer";
const PAR_OWNER = "coverage_payer_par";

const list = (text: string) =>
  text
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);

type Keys<T> = { [K in keyof PayerDetails]-?: NonNullable<PayerDetails[K]> extends T ? K : never }[keyof PayerDetails];
type TextKey = Keys<string>;
type FlagKey = Keys<boolean>;
type NumberKey = Keys<number>;

/**
 * The old Insurance Provider page (add or edit), with its tabs: Insurance Provider,
 * Documents, Notes and History. `:payerId` is `new` for a new provider.
 */
export function InsuranceProviderPage() {
  const { payerId = "new" } = useParams();
  const tenantId = useTenantId();
  const adding = payerId === "new";
  const payers = usePayers(tenantId);
  const payer = adding ? undefined : payers.data?.find((item) => item.payer_id === payerId);
  const header = useMemo(
    () => ({
      title: adding ? "Add Insurance Provider" : "Edit Insurance Provider",
      crumbs: [...ADMIN_CRUMBS, { label: "Insurance Provider", to: PROVIDER_BASE }],
    }),
    [adding],
  );
  useClassicHeader(header);

  if (!adding && (payers.isPending || payers.error)) {
    return (
      <div className="ca-admin-page">
        <LoadState loading={payers.isPending} error={payers.error} onRetry={() => void payers.refetch()} />
      </div>
    );
  }
  if (!adding && !payer) {
    return (
      <div className="ca-admin-page">
        <div className="cc-alert" data-tone="error" role="alert">
          This insurance provider was not found.
        </div>
      </div>
    );
  }

  return (
    <div className="ca-admin-page">
      <Tabs
        label="Insurance Provider"
        items={[
          { id: "provider", label: "Insurance Provider", content: <ProviderForm key={payer?.payer_id ?? "new"} payer={payer} /> },
          { id: "plans", label: "Plans & Groups", content: payer ? <PayerPlansTab payer={payer} /> : null, hidden: adding },
          { id: "documents", label: "Documents", content: payer ? <DocumentsTab payer={payer} /> : null, hidden: adding },
          { id: "notes", label: "Notes", content: payer ? <NotesTab payer={payer} /> : null, hidden: adding },
          { id: "history", label: "History", content: payer ? <HistoryTab payer={payer} /> : null, hidden: adding },
          { id: "intelligence", label: "Connect Intelligence", content: payer ? <ContextPanel screen="payer" recordId={payer.payer_id} /> : null, hidden: adding },
        ]}
      />
    </div>
  );
}

/** The approved workflows and compliance rule groups the provider's selects pick from. */
function useChoices(tenantId: string) {
  const workflows = useQuery({
    queryKey: ["classic", "admin", "workflow-choices", tenantId],
    queryFn: () => fetchDefinitions(tenantId, { state: "approved", limit: 200 }).then((page) => page.rows.map((row) => ({ value: row.id, label: row.name }))),
  });
  const ruleGroups = useQuery({
    queryKey: ["classic", "admin", "compliance-rule-groups", tenantId],
    queryFn: () => fetchRuleSets(tenantId, { owner: "compliance", state: "approved", limit: 200 }).then((page) => page.rows.map((row) => ({ value: row.id, label: row.name || row.kind }))),
  });
  return { workflows: workflows.data ?? [], ruleGroups: ruleGroups.data ?? [] };
}

function ProviderForm({ payer }: { payer?: Payer }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const { run, busy } = useAdminAction();
  const forms = usePayerForms(tenantId);
  const schedules = useSchedules(tenantId);
  const lists = useOwnerLists(tenantId, "coverage");
  const branches = useBranches();
  const { workflows, ruleGroups } = useChoices(tenantId);
  const saved = forms.data?.find((form) => form.payer_id === payer?.payer_id);
  const [code, setCode] = useState(payer?.payer_id ?? "");
  const [value, setValue] = useState<PayerInput>(payer ? payerInput(payer) : EMPTY);
  const [details, setDetails] = useState<PayerDetails>(payer?.details ?? {});
  const [prefixes, setPrefixes] = useState((payer?.member_prefixes ?? []).join(", "));
  const [states, setStates] = useState((payer?.states ?? []).join(", "));
  const [eligibilityId, setEligibilityId] = useState(payer?.source_payer_id ?? "");
  const [claimForm, setClaimForm] = useState<string | null>(null);
  const [typeOfBill, setTypeOfBill] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [par, setPar] = useState(false);
  const canWrite = access.canWrite("coverage.change");
  const form = claimForm ?? saved?.form ?? "";
  const bill = typeOfBill ?? saved?.type_of_bill ?? "";
  const set = <K extends keyof PayerInput>(key: K, next: PayerInput[K]) => setValue((current) => ({ ...current, [key]: next }));
  const schedulesOf = (schedules.data ?? []).filter((schedule) => payer && schedule.payer_id === payer.payer_id);
  const refresh = [["classic", "admin", "payers", tenantId], ["classic", "admin", "payer-forms", tenantId]];
  const identity = value.eligibility_identity ?? {};
  const setIdentity = (key: "tax_id" | "npi", next: string) => set("eligibility_identity", { ...identity, [key]: next });

  const text = (key: TextKey, label: string, extra: { placeholder?: string; maxLength?: number } = {}) => (
    <TextField
      label={label}
      placeholder={extra.placeholder}
      maxLength={extra.maxLength ?? 200}
      value={details[key] ?? ""}
      onChange={(e) => setDetails((current) => ({ ...current, [key]: e.target.value }))}
    />
  );
  const flag = (key: FlagKey, label: string) => (
    <Checkbox label={label} checked={details[key] === true} onChange={(e) => setDetails((current) => ({ ...current, [key]: e.target.checked }))} />
  );
  const choice = (key: TextKey, label: string, options: Option[]) => (
    <SelectField label={label} options={options} placeholder="Select" value={details[key] ?? ""} onChange={(e) => setDetails((current) => ({ ...current, [key]: e.target.value }))} />
  );
  const fromList = (key: TextKey, label: string, listKey: string) => choice(key, label, listOptions(lists.data, listKey));
  const number = (key: NumberKey, label: string) => (
    <TextField
      label={label}
      type="number"
      min={0}
      max={3650}
      value={details[key] == null ? "" : String(details[key])}
      onChange={(e) => setDetails((current) => ({ ...current, [key]: e.target.value === "" ? null : Math.max(0, Math.min(3650, Math.round(Number(e.target.value) || 0))) }))}
    />
  );

  const save = async () => {
    const found: Record<string, string> = {};
    if (!value.name.trim()) found.name = "Provider Name is Required";
    if (!payer && !code.trim()) found.code = "Provider Code is Required";
    const npi = (identity.npi ?? "").trim();
    if (npi && !/^\d{10}$/.test(npi)) found.npi = "NPI is ten digits";
    const rendering = (details.rendering_npi ?? "").trim();
    if (rendering && !/^\d{10}$/.test(rendering)) found.rendering = "Rendering Provider NPI is ten digits";
    setErrors(found);
    if (Object.keys(found).length) return;
    const body: PayerInput = {
      ...value,
      name: value.name.trim(),
      member_prefixes: list(prefixes),
      states: list(states).map((s) => s.toUpperCase()),
      eligibility_identity: { ...identity, npi, tax_id: (identity.tax_id ?? "").trim() },
      details,
    };
    const id = payer?.payer_id ?? code.trim();
    await run(
      async () => {
        const result = payer ? await savePayer(tenantId, id, body) : await addPayer(tenantId, id, body);
        if (form && (form !== saved?.form || bill !== (saved?.type_of_bill ?? ""))) {
          await saveBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdPut(tenantId, id, {
            form: form as "cms1500" | "ub04",
            type_of_bill: form === "ub04" ? bill : "",
          });
        } else if (!form && saved) {
          await removeBillingPayerFormApiV1TenantsTenantIdBillingPayerFormsPayerIdRemovePost(tenantId, id);
        }
        if (eligibilityId.trim() !== (payer?.source_payer_id ?? "")) await mapPayer(tenantId, id, eligibilityId);
        return result;
      },
      payer ? "Insurance Provider updated successfully." : "Insurance Provider added successfully.",
      { refresh, after: () => (payer ? undefined : navigate(`${PROVIDER_BASE}/${encodeURIComponent(id)}`)) },
    );
  };

  const toggleActive = async () => {
    if (!payer) return;
    const activate = !payer.active;
    if (!(await confirm({ message: activate ? "Activate this insurance provider?" : "Inactivate this insurance provider?", danger: !activate }))) return;
    await run(() => setPayerActive(tenantId, payer.payer_id, activate), activate ? "Activated successfully." : "Inactivated successfully.", { refresh });
  };

  const branchOptions = branches.map((branch) => ({ value: branch.id, label: branch.name }));

  return (
    <div className="ca-admin-page" style={{ padding: 0 }}>
      <Card title="General Information">
        <FormGrid>
          <TextField label="Provider Name" required value={value.name} maxLength={200} onChange={(e) => set("name", e.target.value)} error={errors.name} />
          <TextField
            label="Provider Code"
            required={!payer}
            disabled={Boolean(payer)}
            value={code}
            maxLength={40}
            onChange={(e) => setCode(e.target.value)}
            error={errors.code}
            hint={payer ? "The provider code cannot change." : undefined}
          />
          {fromList("tax_type", "Tax type", "tax_type")}
          {text("group", "Group")}
          <TextField label="Member ID Prefix" value={prefixes} onChange={(e) => setPrefixes(e.target.value)} hint="Separate prefixes with commas." />
          <SelectField
            label="Branch Office"
            options={branchOptions}
            placeholder={branchOptions.length ? "All branches" : "Select"}
            value={value.branch_ids?.[0] ?? ""}
            onChange={(e) => set("branch_ids", e.target.value ? [e.target.value] : [])}
            hint="Empty for every branch."
          />
          {text("legacy_code", "Legacy ID")}
          <TextField label="Website" value={value.website} maxLength={300} onChange={(e) => set("website", e.target.value)} />
          {text("provider_number", "Provider #")}
          {fromList("fee_schedule_type", "Fee schedule Type", "fee_schedule_type")}
          <TextField
            label="Fee schedule"
            readOnly
            value={schedulesOf.map((schedule) => schedule.name).join(", ")}
            hint="Fee schedules name their payer on the Fee Schedule page."
          />
          {flag("ignore_creating_order", "Ignore Creating Order")}
          {text("percentage", "Percentage")}
          {flag("override_charges", "Override Charges")}
          {text("custom_field_1", "Custom Field 1")}
          {fromList("additional_classification", "Insurance Additional Classification", "insurance_classification")}
          {text("admin_fee_hcpcs", "Admin Fees HCPCS Code", { maxLength: 20 })}
          {text("admin_fee_percent", "Admin Fees Parcentage")}
          {text("admin_fee_flat", "Admin Fees Flat Amount")}
          {text("physician_first_name", "Physician First Name")}
          {text("physician_last_name", "Physician Last Name")}
          <TextField
            label="Rendering Provider NPI"
            placeholder="xxxxxxxxxx"
            maxLength={10}
            value={details.rendering_npi ?? ""}
            onChange={(e) => setDetails((current) => ({ ...current, rendering_npi: e.target.value }))}
            error={errors.rendering}
          />
          {text("shared_taxonomy_24j", "24J Shared Taxonomy Code")}
          {text("billing_taxonomy", "Billing Provider Taxonomy Code")}
          {fromList("payment_terms", "Payment Terms", "payment_terms")}
          {text("penalty_hcpcs", "Penalty HCPCS Code", { maxLength: 20 })}
          {text("penalty_percent", "Penalty Charges Parcentage")}
          {text("penalty_flat", "Penalty Charges Flat Amount")}
          {choice("penalty_workflow", "Penalty Workflow", workflows)}
          {flag("wfs_post_penalty", "Set WFS Post Penalty Charges")}
          {text("invoice_message", "Invoice Message")}
          <TextField
            label="Appeal Days"
            type="number"
            min={0}
            value={String(value.appeal_days ?? 0)}
            onChange={(e) => set("appeal_days", Math.max(0, Number(e.target.value) || 0))}
          />
          <TextField label="States" value={states} onChange={(e) => setStates(e.target.value)} hint="Two-letter states, separated by commas." />
        </FormGrid>
      </Card>

      <Card title="Billing Address">
        <TextArea label="Claims Address" rows={3} maxLength={500} value={value.claims_address} onChange={(e) => set("claims_address", e.target.value)} />
      </Card>

      <Card title="Portal Registration">
        <FormGrid>
          {fromList("portal_type", "Type", "portal_type")}
          <TextField label="Phone" value={value.phone} maxLength={30} onChange={(e) => set("phone", e.target.value)} />
          <TextField label="Fax" placeholder="xxx-xxx-xxxx" value={value.fax} maxLength={30} onChange={(e) => set("fax", e.target.value)} />
          {text("portal_email", "Email")}
          {text("portal_claims", "Claims")}
          <TextField label="Authorization" value={value.auth_fax} maxLength={30} onChange={(e) => set("auth_fax", e.target.value)} hint="The fax number authorization requests go to." />
          {text("verification_url", "Verification URL")}
          {text("portal_comment", "Comment")}
        </FormGrid>
      </Card>

      <Card title="Insurance Note">
        <TextArea label="Insurance Note" rows={3} maxLength={2000} value={value.notes} onChange={(e) => set("notes", e.target.value)} />
      </Card>

      <Card title="Compliance">
        <FormGrid>
          {flag("mark_compliant", "Mark Compliant")}
          {flag("tracking_bucket", "Tracking Bucket")}
          {fromList("bucket", "Bucket", "compliance_bucket")}
          {choice("rule_group", "Rule Group", ruleGroups)}
          {flag("long_term_report", "Download Long-Term Compliance Report")}
          {choice("long_term_rule_group", "Long Term Rule Group", ruleGroups)}
          {number("interval_days", "Set Interval Days")}
        </FormGrid>
      </Card>

      <Card title="Eligibility">
        <FormGrid>
          <TextField label="Tax ID" placeholder="xx-xxxxxxx" maxLength={15} value={identity.tax_id ?? ""} onChange={(e) => setIdentity("tax_id", e.target.value)} />
          <TextField label="NPI" placeholder="xxxxxxxxxx" maxLength={10} value={identity.npi ?? ""} onChange={(e) => setIdentity("npi", e.target.value)} error={errors.npi} />
          <TextField
            label="Eligibility Payer"
            value={eligibilityId}
            maxLength={40}
            disabled={!payer}
            onChange={(e) => setEligibilityId(e.target.value)}
            hint={payer ? "The eligibility provider's id for this payer. Empty uses the provider code." : "Set after the provider is saved."}
          />
          {flag("default_covered", "Default Covered")}
          <Checkbox label="Medicare" checked={value.medicare} onChange={(e) => set("medicare", e.target.checked)} />
          {fromList("insurance_type", "Insurance Type", "payer_type")}
          {fromList("eligibility_field_config", "Eligibility Insurance Field Configuration", "eligibility_field_config")}
          {fromList("preferred_provider", "Preferred Provider", "eligibility_provider")}
          {fromList("service_type", "Service Type", "service_type")}
          {fromList("default_network", "Default Network Coverage", "plan_network")}
        </FormGrid>
      </Card>

      <Card title="BILLING PAYER CONFIGURATION">
        <FormGrid>
          {flag("facility_billing", "Facility Billing")}
          <TextField
            label="Billing Payer"
            value={value.route_ids?.claims ?? ""}
            maxLength={80}
            onChange={(e) => set("route_ids", { ...(value.route_ids ?? {}), claims: e.target.value })}
            hint="The clearing house payer id claims are sent to."
          />
          {fromList("transmission_type", "Transmission Type", "transmission_type")}
          {fromList("submission", "Submission", "submission_method")}
          {flag("enrollment_required", "Enrollment Required")}
          <SelectField label="Claim Form" options={CLAIM_FORMS} placeholder="Select" value={form} onChange={(e) => setClaimForm(e.target.value)} />
          {form === "ub04" ? <TextField label="Type of Bill" maxLength={4} value={bill} onChange={(e) => setTypeOfBill(e.target.value)} /> : null}
          {flag("send_advance_payment", "Send Adv. Payment info in Claim")}
          {fromList("pricing_methodology", "Pricing Methodology", "pricing_methodology")}
          {flag("hcpcs_description_in_claims", "Add HCPC Description in Claims")}
          {flag("taxonomy_in_24j", "Send Taxonomy Code in 24J Shaded")}
          {flag("auto_claim_status", "Check Claim Status Automatically")}
          {number("status_after_days", "Send Request After Days Outstanding")}
          {choice("workflow_after_request", "Set Workflow After Request Sent", workflows)}
          {number("response_wait_days", "Days To Wait For Request Response")}
          {choice("workflow_no_response", "Set Workflow If No Response", workflows)}
        </FormGrid>
      </Card>

      {payer ? <ScrubbingConfiguration payer={payer} /> : null}

      <Card title="Remits">
        <FormGrid>
          {text("remit_contact", "Contact Name")}
          {fromList("remit_type", "Type", "remit_type")}
          {text("remit_phone", "Phone", { maxLength: 30 })}
          {text("remit_email", "Email")}
          {text("remit_payer_name", "Payer Name")}
          {text("remit_url", "URL")}
          {text("remit_comments", "Comments")}
        </FormGrid>
      </Card>

      <div className="ca-admin-actions">
        {payer ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setPar(true)}>
            PAR Document
          </button>
        ) : null}
        {payer && canWrite ? (
          <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => void toggleActive()}>
            {payer.active ? "Inactivate" : "Activate"}
          </button>
        ) : null}
        {canWrite ? (
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void save()}>
            {payer ? "Update" : "Save"}
          </button>
        ) : null}
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => navigate(PROVIDER_BASE)}>
          Cancel
        </button>
      </div>
      {par && payer ? <ParDocumentDialog payer={payer} onClose={() => setPar(false)} /> : null}
    </div>
  );
}

/* ---------- scrubbing configuration ---------- */

interface CheckRow {
  key: string;
  label: string;
  severity: string;
}

const SCRUB_OWNER = "billing";
const SCRUB_KIND = "claim_scrub";
const SEVERITY: Option[] = [
  { value: "", label: "Default" },
  { value: "error", label: "Error" },
  { value: "warning", label: "Warning" },
  { value: "off", label: "Off" },
];

function scrubChecksOf(ruleSet: RuleSet | undefined): Record<string, string> {
  const checks = (ruleSet?.body as { checks?: Record<string, string> } | undefined)?.checks;
  return checks && typeof checks === "object" ? { ...checks } : {};
}

/** The old per-payer scrubbing configuration: each claim check as error, warning or off for
 *  this payer, kept as the payer's `claim_scrub` rule set. Saving approves it, so it applies
 *  from today; "Default" uses the organization's setting. */
function ScrubbingConfiguration({ payer }: { payer: Payer }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const { run, busy } = useAdminAction();
  const checks = useQuery({ queryKey: ["classic", "admin", "scrub-checks", tenantId], queryFn: () => fetchChecks(tenantId) });
  const ruleSets = useQuery({
    queryKey: ["classic", "admin", "payer-scrub", tenantId, payer.payer_id],
    queryFn: () => fetchRuleSets(tenantId, { owner: SCRUB_OWNER, kind: SCRUB_KIND, limit: 200 }).then((page) => page.rows.filter((row) => row.scope?.payer_id === payer.payer_id)),
  });
  const approved = ruleSets.data?.find((row) => row.state === "approved");
  const draft = ruleSets.data?.find((row) => row.state === "draft");
  const [changes, setChanges] = useState<Record<string, string> | null>(null);
  const current = changes ?? scrubChecksOf(draft ?? approved);
  const canWrite = access.canWrite("rules.change") && access.canWrite("rules.approve");
  const columns: GridColumn<CheckRow>[] = [
    { id: "key", header: "Error Code" },
    { id: "severity", header: "Error Type", value: (row) => SEVERITY.find((item) => item.value === row.severity)?.label ?? row.severity },
    {
      id: "payer",
      header: "For This Payer",
      value: (row) => SEVERITY.find((item) => item.value === (current[row.key] ?? ""))?.label ?? "",
      cell: (row) =>
        canWrite ? (
          <select
            className="cc-select"
            aria-label={`${row.key} for this payer`}
            value={current[row.key] ?? ""}
            onClick={(event) => event.stopPropagation()}
            onChange={(event) => {
              const next = { ...current };
              if (event.target.value) next[row.key] = event.target.value;
              else delete next[row.key];
              setChanges(next);
            }}
          >
            {SEVERITY.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        ) : (
          (SEVERITY.find((item) => item.value === (current[row.key] ?? ""))?.label ?? "")
        ),
    },
    { id: "group", header: "Error Group", value: () => "Claim" },
    { id: "module", header: "Error Module", value: () => "Billing" },
    { id: "by", header: "Created By", value: () => (approved?.approved_by ? "Organization" : ""), hidden: true },
    { id: "label", header: "Error Message" },
    { id: "description", header: "Error Description", value: (row) => row.label, hidden: true },
    { id: "on", header: "Created On", value: () => formatDateTime(approved?.approved_at), hidden: true },
  ];
  const save = async () => {
    const body = { checks: current };
    const today = new Date().toISOString().slice(0, 10);
    await run(
      async () => {
        const target = draft
          ? await saveDraft(tenantId, draft.id, { body, note: `Scrub checks for ${payer.name}` })
          : await addDraft(tenantId, {
              owner: SCRUB_OWNER,
              kind: SCRUB_KIND,
              scope: { payer_id: payer.payer_id },
              body,
              name: `Scrub checks for ${payer.name}`,
              note: "Set on the Insurance Provider page",
            });
        return approveRuleSet(tenantId, target.id, today, "Set on the Insurance Provider page");
      },
      "Scrubbing configuration saved successfully.",
      { refresh: [["classic", "admin", "payer-scrub", tenantId, payer.payer_id]], after: () => setChanges(null) },
    );
  };
  return (
    <Card title="BILLING PAYER SCRUBBING CONFIGURATION">
      <LoadState loading={checks.isPending || ruleSets.isPending} error={checks.error ?? ruleSets.error}>
        <DataGrid label="Billing payer scrubbing configuration" columns={columns} rows={checks.data ?? []} rowKey={(row) => row.key} defaultPageSize={10} />
      </LoadState>
      {canWrite ? (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={busy || changes === null} onClick={() => void save()}>
            Save Scrubbing Configuration
          </button>
        </div>
      ) : null}
    </Card>
  );
}

/* ---------- PAR documents ---------- */

const PAR_KINDS: Option[] = [
  { value: "input", label: "Input Box" },
  { value: "radio", label: "Radio Box" },
  { value: "check", label: "Check Box" },
];

async function upload(tenantId: string, ownerType: string, ownerId: string, kind: string, title: string, file: File) {
  if (file.size > UPLOAD_LIMIT) throw new Error(`${file.name} is larger than 25 MB.`);
  return uploadDocument(tenantId, {
    owner_type: ownerType,
    owner_id: ownerId,
    kind,
    title: title || file.name,
    content_type: file.type || "application/pdf",
    data: await readBase64(file),
  });
}

function usePayerDocuments(tenantId: string, ownerType: string, ownerId: string | null | undefined) {
  return useQuery({
    queryKey: ["classic", "admin", "payer-documents", tenantId, ownerType, ownerId],
    enabled: Boolean(ownerId),
    queryFn: () => fetchDocuments(tenantId, { owner_type: ownerType, owner_id: ownerId!, limit: 200 }).then((page) => page.rows),
  });
}

/** The old "PAR Documents" pop-up: the payer's participation agreements (PDF) and the fields
 *  to fill on them (Input Box, Radio Box, Check Box). */
function ParDocumentDialog({ payer, onClose }: { payer: Payer; onClose: () => void }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const who = useWho();
  const { run, busy } = useAdminAction();
  const ownerId = payer.record_id;
  const documents = usePayerDocuments(tenantId, PAR_OWNER, ownerId);
  const [search, setSearch] = useState("");
  const [fields, setFields] = useState<string[]>(payer.details?.par_fields ?? []);
  const [fieldKind, setFieldKind] = useState("input");
  const [fieldLabel, setFieldLabel] = useState("");
  const canUpload = access.canWrite("documents.change");
  const canWrite = access.canWrite("coverage.change");
  const refresh = [["classic", "admin", "payer-documents", tenantId, PAR_OWNER, ownerId]];
  const term = search.trim().toLowerCase();
  const rows = (documents.data ?? []).filter((doc) => !term || doc.title.toLowerCase().includes(term));
  const shownFields = fields.filter((field) => !term || field.toLowerCase().includes(term));
  const columns: GridColumn<StoredDocument>[] = [
    { id: "title", header: "Document Name" },
    { id: "by", header: "Uploaded By", value: (row) => who(row.created_by, row.source) },
    { id: "on", header: "Uploaded On", value: (row) => formatDateTime(row.received_at) },
    {
      id: "open",
      header: "",
      sortable: false,
      filter: false,
      cell: (row) => (
        <button
          type="button"
          className="ca-admin-link"
          onClick={(event) => {
            event.stopPropagation();
            void run(() => downloadDocument(tenantId, row.id).then(saveFile), "");
          }}
        >
          Download
        </button>
      ),
    },
  ];
  const saveFields = (next: string[]) =>
    run(() => savePayer(tenantId, payer.payer_id, { ...payerInput(payer), details: { ...(payer.details ?? {}), par_fields: next } }), "PAR fields saved successfully.", {
      refresh: [["classic", "admin", "payers", tenantId]],
      after: () => setFields(next),
    });
  return (
    <Dialog
      title="PAR Documents"
      onClose={onClose}
      width={900}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Close
        </button>
      }
    >
      {ownerId ? (
        <>
          <FileUpload
            accept=".pdf"
            maxMb={25}
            disabled={!canUpload || busy}
            onFiles={(files) =>
              void run(async () => {
                for (const file of files) await upload(tenantId, PAR_OWNER, ownerId, "OT", `PAR - ${file.name}`, file);
              }, "PAR document uploaded successfully.", { refresh })
            }
          />
          <TextField label="Search" placeholder="Search" value={search} onChange={(e) => setSearch(e.target.value)} />
          <LoadState loading={documents.isPending} error={documents.error}>
            <DataGrid label="PAR documents" columns={columns} rows={rows} rowKey={(row) => row.id} defaultPageSize={10} />
          </LoadState>
        </>
      ) : (
        <div className="cc-alert" data-tone="info">
          Save the insurance provider before adding PAR documents.
        </div>
      )}
      <h3 className="ca-admin-section-title">PAR Fields</h3>
      {canWrite ? (
        <FormGrid>
          <SelectField label="Field Type" options={PAR_KINDS} value={fieldKind} onChange={(e) => setFieldKind(e.target.value)} />
          <TextField label="Field Label" maxLength={120} value={fieldLabel} onChange={(e) => setFieldLabel(e.target.value)} />
          <div className="ca-admin-actions">
            <button
              type="button"
              className="cc-btn"
              disabled={busy || !fieldLabel.trim()}
              onClick={() => {
                const entry = `${fieldKind}:${fieldLabel.trim()}`;
                if (!fields.includes(entry)) void saveFields([...fields, entry]).then(() => setFieldLabel(""));
              }}
            >
              Add Field
            </button>
          </div>
        </FormGrid>
      ) : null}
      <table className="ca-admin-matrix">
        <thead>
          <tr>
            <th>Field Type</th>
            <th>Field Label</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {shownFields.length ? (
            shownFields.map((field) => {
              const [kind, ...rest] = field.split(":");
              return (
                <tr key={field}>
                  <td>{PAR_KINDS.find((item) => item.value === kind)?.label ?? kind}</td>
                  <td>{rest.join(":")}</td>
                  <td>
                    {canWrite ? (
                      <button type="button" className="ca-admin-link" disabled={busy} onClick={() => void saveFields(fields.filter((item) => item !== field))}>
                        Remove
                      </button>
                    ) : null}
                  </td>
                </tr>
              );
            })
          ) : (
            <tr>
              <td colSpan={3}>No Rows To Show</td>
            </tr>
          )}
        </tbody>
      </table>
    </Dialog>
  );
}

/* ---------- documents ---------- */

function DocumentsTab({ payer }: { payer: Payer }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const who = useWho();
  const lists = useOwnerLists(tenantId, "documents");
  const { run, busy } = useAdminAction();
  const ownerId = payer.record_id;
  const documents = usePayerDocuments(tenantId, DOCUMENT_OWNER, ownerId);
  const [kind, setKind] = useState("");
  const [title, setTitle] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState("");
  const canUpload = access.canWrite("documents.change");
  const refresh = [["classic", "admin", "payer-documents", tenantId, DOCUMENT_OWNER, ownerId]];
  const columns: GridColumn<StoredDocument>[] = [
    {
      id: "name",
      header: "Document Name",
      value: (row) => row.title,
      cell: (row) => (
        <button
          type="button"
          className="ca-admin-link"
          onClick={(event) => {
            event.stopPropagation();
            void run(() => downloadDocument(tenantId, row.id).then(saveFile), "");
          }}
        >
          {row.title}
        </button>
      ),
    },
    { id: "type", header: "Document Type", value: (row) => listLabel(lists.data, "document_type", row.kind) },
    { id: "by", header: "Uploaded By", value: (row) => who(row.created_by, row.source) },
    { id: "on", header: "Uploaded On", value: (row) => formatDateTime(row.received_at) },
    {
      id: "remove",
      header: "",
      sortable: false,
      filter: false,
      cell: (row) =>
        canUpload ? (
          <button
            type="button"
            className="ca-admin-link"
            onClick={(event) => {
              event.stopPropagation();
              void run(() => setDocumentActive(tenantId, row.id, false), "Document removed successfully.", { refresh });
            }}
          >
            Remove
          </button>
        ) : null,
    },
  ];
  const send = async () => {
    if (!kind) return setError("Document Type is Required");
    if (!files.length) return setError("Choose a file to upload");
    setError("");
    await run(
      async () => {
        for (const file of files) await upload(tenantId, DOCUMENT_OWNER, ownerId!, kind, files.length === 1 ? title.trim() : "", file);
      },
      "Document uploaded successfully.",
      {
        refresh,
        after: () => {
          setFiles([]);
          setTitle("");
        },
      },
    );
  };
  if (!ownerId) {
    return (
      <Card title="Documents">
        <div className="cc-alert" data-tone="info">
          Save the insurance provider before adding documents.
        </div>
      </Card>
    );
  }
  return (
    <Card title="Documents">
      {canUpload ? (
        <>
          <FormGrid>
            <SelectField label="Document Type" required options={listOptions(lists.data, "document_type")} placeholder="Select" value={kind} onChange={(e) => setKind(e.target.value)} />
            <TextField label="Document Name" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} hint="Empty uses the file name." />
          </FormGrid>
          <FileUpload accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt" maxMb={25} onFiles={setFiles} />
          {error ? (
            <div className="cc-alert" data-tone="error" role="alert">
              {error}
            </div>
          ) : null}
          <div className="ca-admin-actions">
            <button type="button" className="cc-btn" disabled={busy} onClick={() => void send()}>
              Upload
            </button>
          </div>
        </>
      ) : null}
      <LoadState loading={documents.isPending} error={documents.error} onRetry={() => void documents.refetch()}>
        <DataGrid label="Insurance provider documents" columns={columns} rows={documents.data ?? []} rowKey={(row) => row.id} />
      </LoadState>
    </Card>
  );
}

/** The old Notes tab. The new API keeps one note per payer; it is edited here. */
function NotesTab({ payer }: { payer: Payer }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const { run, busy } = useAdminAction();
  const [text, setText] = useState(payer.notes);
  return (
    <Card title="Notes">
      <TextArea label="Note" rows={8} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
      {access.canWrite("coverage.change") ? (
        <div className="ca-admin-actions">
          <button
            type="button"
            className="cc-btn"
            disabled={busy || text === payer.notes}
            onClick={() =>
              void run(() => savePayer(tenantId, payer.payer_id, { ...payerInput(payer), notes: text }), "Note saved successfully.", {
                refresh: [["classic", "admin", "payers", tenantId]],
              })
            }
          >
            Save
          </button>
        </div>
      ) : null}
    </Card>
  );
}

const ACTION: Record<string, string> = { added: "Added", changed: "Changed", removed: "Removed" };

/** The old History tab: every change to the insurance provider, newest first. */
function HistoryTab({ payer }: { payer: Payer }) {
  const tenantId = useTenantId();
  const who = useWho();
  const history = useQuery({
    queryKey: ["classic", "admin", "payer-history", tenantId, payer.payer_id, payer.record_id],
    queryFn: () => fetchPayerHistory(tenantId, payer.payer_id),
  });
  const rows: Change[] = [...(history.data ?? [])].sort((a, b) => b.occurred_at.localeCompare(a.occurred_at));
  return (
    <Card title="History">
      <LoadState loading={history.isPending} error={history.error} onRetry={() => void history.refetch()}>
        <table className="ca-admin-matrix">
          <thead>
            <tr>
              <th>Date and Time</th>
              <th>Change By</th>
              <th>Change</th>
            </tr>
          </thead>
          <tbody>
            {rows.length ? (
              rows.map((row) => (
                <tr key={row.id}>
                  <td>{formatDateTime(row.occurred_at)}</td>
                  <td>{who(row.actor_id, row.actor_kind === "person" ? null : row.actor_kind)}</td>
                  <td>
                    {ACTION[row.action] ?? row.action}
                    {row.fields.length ? `: ${row.fields.join(", ")}` : ""}
                  </td>
                </tr>
              ))
            ) : (
              <tr>
                <td colSpan={3}>No Rows To Show</td>
              </tr>
            )}
          </tbody>
        </table>
      </LoadState>
    </Card>
  );
}

