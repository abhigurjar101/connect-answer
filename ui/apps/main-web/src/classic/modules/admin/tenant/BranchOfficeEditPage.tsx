import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";

import { fetchSchedules } from "../../../../features/billing/api";
import { fetchOrderTypes } from "../../../../features/orders/orderTypesApi";
import {
  addBranch,
  addTicketTemplate,
  emptyBranchDetails,
  fetchBranchChoices,
  fetchBranches,
  fetchPeople,
  fetchProfile,
  setTicketTemplateActive,
  updateBranch,
  type Branch,
  type BranchDetails,
  type BranchInput,
  type TicketTemplate,
} from "../../../../features/workspace/api";
import {
  AddressBlock,
  Card,
  Checkbox,
  DataGrid,
  Dialog,
  EMPTY_ADDRESS,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  type AddressValue,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { ADMIN_BASE, GridButtons, useAdminAction, useTenantId } from "../shared";
import { branchesKey } from "./BranchOfficePage";

/**
 * The old Add / Edit Branch Office page: the "Branch Office" tab (General Information,
 * Billing Address, Pay to Address) and the "Delivery Ticket Template" tab. `:branchId` is
 * "new" for a new branch.
 */
export function BranchOfficeEditPage() {
  const { branchId = "new" } = useParams();
  const tenantId = useTenantId();
  const branches = useQuery({ queryKey: branchesKey(tenantId), queryFn: () => fetchBranches(tenantId) });
  const branch = branchId === "new" ? null : (branches.data?.find((item) => item.id === branchId) ?? null);
  const missing = branchId !== "new" && branches.isSuccess && !branch;

  return (
    <div className="ca-admin-page">
      <LoadState
        loading={branchId !== "new" && branches.isPending}
        error={branches.error ?? (missing ? new Error("This branch office was not found.") : undefined)}
      >
        <Tabs
          label="Branch Office"
          items={[
            { id: "info", label: "Branch Office", content: <BranchInfo key={branch?.id ?? "new"} branch={branch} /> },
            { id: "pdf", label: "Delivery Ticket Template", content: branch ? <DeliveryTicket branch={branch} /> : null, hidden: !branch },
          ]}
        />
      </LoadState>
    </div>
  );
}

interface Form {
  name: string;
  tax_id: string;
  bank_account: string;
  npi: string;
  ptan: string;
  taxonomy_code: string;
  phone: string;
  default_billing: boolean;
  address: AddressValue;
  details: BranchDetails;
}

function formOf(branch: Branch | null): Form {
  return {
    name: branch?.name ?? "",
    tax_id: "",
    bank_account: "",
    npi: branch?.npi ?? "",
    ptan: branch?.ptan ?? "",
    taxonomy_code: branch?.taxonomy_code ?? "",
    phone: branch?.phone ?? "",
    default_billing: branch?.default_billing ?? false,
    address: branch ? { ...branch.address, timezone: branch.time_zone } : { ...EMPTY_ADDRESS, timezone: "" },
    details: { ...emptyBranchDetails(), ...(branch?.details ?? {}) },
  };
}

const NPI = /^\d{10}$/;
const CLIA = /^[0-9A-Za-z]{10}$/;
const PHONE = /^\D*1?\D*(\d\D*){10}$/;
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

function BranchInfo({ branch }: { branch: Branch | null }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const action = useAdminAction();
  const canChange = access.canWrite("organization.setup") || access.canManage;
  const choices = useQuery({ queryKey: ["classic", "admin", "branch-choices", tenantId], queryFn: () => fetchBranchChoices(tenantId) });
  const profile = useQuery({ queryKey: ["classic", "admin", "profile", tenantId], queryFn: () => fetchProfile(tenantId) });
  const schedules = useQuery({
    queryKey: ["classic", "admin", "branch-fee-schedules", tenantId],
    queryFn: () => fetchSchedules(tenantId, { limit: 200 }),
    retry: false,
  });
  const [form, setForm] = useState<Form>(() => formOf(branch));
  const [errors, setErrors] = useState<Record<string, string>>({});
  useEffect(() => setForm(formOf(branch)), [branch]);
  const set = <K extends keyof Form>(key: K) => (value: Form[K]) => setForm((before) => ({ ...before, [key]: value }));
  const detail = <K extends keyof BranchDetails>(key: K) => (value: BranchDetails[K]) =>
    setForm((before) => ({ ...before, details: { ...before.details, [key]: value } }));
  const back = () => navigate(`${ADMIN_BASE}/branch-office`);
  const d = form.details;

  const save = async () => {
    const found: Record<string, string> = {};
    if (!form.name.trim()) found.name = "Branch Name is Required";
    if (form.npi && !NPI.test(form.npi)) found.npi = "NPI must be 10 digits";
    if (d.rendering_npi && !NPI.test(d.rendering_npi)) found.rendering_npi = "NPI must be 10 digits";
    if (form.tax_id && !/^\d{2}-?\d{7}$/.test(form.tax_id) && !/^\d{3}-?\d{2}-?\d{4}$/.test(form.tax_id)) found.tax_id = "Tax ID must look like xx-xxxxxxx";
    if (form.bank_account && !/^[\d\s-]{4,17}$/.test(form.bank_account)) found.bank_account = "Bank Account # must be 4 to 17 digits";
    if (d.performing_clia && !CLIA.test(d.performing_clia)) found.performing_clia = "CLIA must be 10 letters or digits";
    if (d.reporting_clia && !CLIA.test(d.reporting_clia)) found.reporting_clia = "CLIA must be 10 letters or digits";
    if (d.alternate_phone && !PHONE.test(d.alternate_phone)) found.alternate_phone = "Enter a 10 digit phone number";
    if (d.fax && !PHONE.test(d.fax)) found.fax = "Enter a 10 digit fax number";
    if (d.email && !EMAIL.test(d.email)) found.email = "Enter a valid email";
    setErrors(found);
    if (Object.keys(found).length) return;
    const { timezone, ...address } = form.address;
    const { ticket_templates: _kept, ...details } = d;
    const body: BranchInput = {
      name: form.name.trim(),
      npi: form.npi,
      ptan: form.ptan,
      taxonomy_code: form.taxonomy_code,
      phone: form.phone,
      default_billing: form.default_billing,
      time_zone: timezone ?? "",
      address,
      details,
      ...(form.tax_id ? { tax_id: form.tax_id } : {}),
      ...(form.bank_account ? { bank_account: form.bank_account } : {}),
    };
    await action.run(
      () => (branch ? updateBranch(tenantId, branch.id, body) : addBranch(tenantId, body)),
      branch ? "Branch Office updated successfully." : "Branch Office added successfully.",
      { refresh: [branchesKey(tenantId)], after: back },
    );
  };

  const disabled = !canChange;
  const text = (key: keyof BranchDetails, label: string, extra: { placeholder?: string } = {}) => (
    <TextField
      label={label}
      {...extra}
      value={String(d[key] ?? "")}
      error={errors[key]}
      disabled={disabled}
      onChange={(event) => detail(key)(event.target.value as never)}
    />
  );
  const check = (key: "in_house" | "default_npi" | "default_branch", label: string) => (
    <Checkbox label={label} checked={d[key]} disabled={disabled} onChange={(event) => detail(key)(event.target.checked)} />
  );
  const companies = [profile.data?.legal_name, d.company].filter((name, at, all): name is string => !!name && all.indexOf(name) === at);
  const schedulesShown = (schedules.data?.rows ?? []).filter((row) => row.active || row.id === d.fee_schedule_id);

  return (
    <>
      <Card title="General Information">
        <FormGrid>
          {check("in_house", "In-House")}
          <Checkbox
            label="Default Billing Address"
            checked={form.default_billing}
            disabled={disabled}
            onChange={(event) => set("default_billing")(event.target.checked)}
          />
          {check("default_npi", "Default NPI")}
          {check("default_branch", "Default Branch")}
          <SelectField
            label="Company"
            placeholder="Select"
            value={d.company}
            disabled={disabled}
            options={companies.map((name) => ({ value: name, label: name }))}
            onChange={(event) => detail("company")(event.target.value)}
          />
          <TextField label="Branch Name" required value={form.name} error={errors.name} disabled={disabled} onChange={(event) => set("name")(event.target.value)} />
          {text("alias_name", "Branch Alias Name")}
          <SelectField
            label="Tax ID Type"
            placeholder="Select"
            value={d.tax_id_type}
            disabled={disabled}
            options={choices.data?.tax_id_types ?? []}
            onChange={(event) => detail("tax_id_type")(event.target.value)}
          />
          <TextField
            label="Tax ID"
            placeholder="xx-xxxxxxx"
            value={form.tax_id}
            error={errors.tax_id}
            disabled={disabled}
            hint={branch?.tax_id_last4 ? `Saved: ending ${branch.tax_id_last4}. Leave empty to keep it.` : undefined}
            onChange={(event) => set("tax_id")(event.target.value)}
          />
          <TextField label="NPI" placeholder="xxxxxxxxxx" value={form.npi} error={errors.npi} disabled={disabled} onChange={(event) => set("npi")(event.target.value)} />
          <TextField label="PTAN" value={form.ptan} disabled={disabled} onChange={(event) => set("ptan")(event.target.value)} />
          <TextField label="Taxonomy Code" value={form.taxonomy_code} disabled={disabled} onChange={(event) => set("taxonomy_code")(event.target.value)} />
          {text("branch_no", "Branch No")}
          {text("dba", "D/B/A (Trade Name)")}
          {text("legacy_reference", "Legacy Reference")}
          {text("bank_name", "Bank Name")}
          <TextField
            label="Bank Account #"
            placeholder="Bank Account Number"
            value={form.bank_account}
            error={errors.bank_account}
            disabled={disabled}
            autoComplete="off"
            hint={branch?.bank_account_last4 ? `Saved: ending ${branch.bank_account_last4}. Leave empty to keep it.` : undefined}
            onChange={(event) => set("bank_account")(event.target.value)}
          />
          {text("performing_clia", "Performing Facility CLIA")}
          {text("reporting_clia", "Reporting Facility CLIA")}
          <SelectField
            label="Fee Schedule"
            placeholder="Select"
            value={d.fee_schedule_id ?? ""}
            disabled={disabled}
            hint={schedules.isError ? "The fee schedules could not be loaded." : undefined}
            options={schedulesShown.map((row) => ({ value: row.id, label: row.name }))}
            onChange={(event) => detail("fee_schedule_id")(event.target.value || null)}
          />
          <SelectField
            label="Facility Contract Type"
            placeholder="Select"
            value={d.facility_contract_type}
            disabled={disabled}
            options={choices.data?.contract_types ?? []}
            onChange={(event) => detail("facility_contract_type")(event.target.value)}
          />
          {text("physician_first_name", "Physician First Name")}
          {text("physician_last_name", "Physician Last Name")}
          {text("facility_name_box32", "Facility Name (Box No. 32)")}
          {text("rendering_npi", "Rendering Provider NPI", { placeholder: "xxxxxxxxxx" })}
          {text("shared_taxonomy_24j", "24J Shared Taxonomy Code")}
          <SelectField
            label="Payment Provider"
            placeholder="Select"
            value={d.payment_provider}
            disabled={disabled}
            options={choices.data?.payment_providers ?? []}
            onChange={(event) => detail("payment_provider")(event.target.value)}
          />
        </FormGrid>
        <TextArea label="Notes" value={d.notes} disabled={disabled} onChange={(event) => detail("notes")(event.target.value)} />
      </Card>
      <Card title="Billing Address">
        <AddressBlock value={form.address} onChange={set("address")} disabled={disabled} showTimezone />
        <FormGrid>
          <SelectField
            label="Preferred Contact Method"
            placeholder="Select"
            value={d.preferred_contact_method}
            disabled={disabled}
            options={choices.data?.contact_methods ?? []}
            onChange={(event) => detail("preferred_contact_method")(event.target.value)}
          />
          <TextField label="Phone" placeholder="xxx-xxx-xxxx" value={form.phone} disabled={disabled} onChange={(event) => set("phone")(event.target.value)} />
          {text("alternate_phone", "Alternate Phone", { placeholder: "xxx-xxx-xxxx" })}
          {text("fax", "Fax", { placeholder: "xxx-xxx-xxxx" })}
          {text("email", "Email")}
        </FormGrid>
      </Card>
      <Card title="Pay to Address">
        <p className="cc-field-hint">Leave empty to use the billing address on claims.</p>
        <AddressBlock value={d.pay_to} onChange={(next) => detail("pay_to")(next)} disabled={disabled} />
      </Card>
      {canChange ? (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={back}>
            Cancel
          </button>
        </div>
      ) : null}
    </>
  );
}

/** The old "Delivery Ticket Template" tab: the order form wording this branch prints its
 *  delivery tickets with, one per order type (or one for every type). */
function DeliveryTicket({ branch }: { branch: Branch }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const canChange = access.canWrite("organization.setup") || access.canManage;
  const people = useQuery({ queryKey: ["classic", "admin", "people", tenantId], queryFn: () => fetchPeople(tenantId), retry: false });
  const types = useQuery({ queryKey: ["classic", "admin", "order-types", tenantId], queryFn: () => fetchOrderTypes(tenantId), retry: false });
  const [adding, setAdding] = useState(false);
  const [orderType, setOrderType] = useState("");
  const names = new Map((people.data?.members ?? []).map((member) => [member.user_id, member.full_name || member.email]));
  const typeLabel = (code: string) => (code ? (types.data?.find((item) => item.code === code)?.label ?? code) : "All order types");
  const rows = branch.details?.ticket_templates ?? [];

  const switchTo = (row: TicketTemplate, active: boolean) =>
    action.run(() => setTicketTemplateActive(tenantId, branch.id, row.id, active), active ? "Template reactivated." : "Template deactivated.", {
      refresh: [branchesKey(tenantId)],
    });

  const columns: GridColumn<TicketTemplate>[] = [
    { id: "status", header: "Status", value: (row) => (row.active ? "Active" : "Inactive") },
    { id: "template", header: "PDF Template", value: (row) => typeLabel(row.order_type) },
    { id: "branch", header: "Branch Office", value: () => branch.name },
    { id: "created_by", header: "Created By", value: (row) => (row.created_by ? (names.get(row.created_by) ?? "") : "") },
    { id: "created_on", header: "Created On", value: (row) => row.created_at, cell: (row) => new Date(row.created_at).toLocaleDateString() },
    ...(canChange
      ? [
          {
            id: "actions",
            header: "",
            sortable: false,
            filter: false as const,
            cell: (row: TicketTemplate) => (
              <button type="button" className="cc-btn cc-btn-stroked" disabled={action.busy} onClick={() => void switchTo(row, !row.active)}>
                {row.active ? "Deactivate" : "Reactivate"}
              </button>
            ),
          },
        ]
      : []),
  ];

  const add = async () => {
    await action.run(() => addTicketTemplate(tenantId, branch.id, orderType), "Template added.", {
      refresh: [branchesKey(tenantId)],
      after: () => setAdding(false),
    });
  };

  return (
    <>
      <DataGrid
        label="Delivery Ticket Template"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        toolbar={
          canChange ? (
            <GridButtons>
              <button
                type="button"
                className="cc-btn"
                onClick={() => {
                  setOrderType("");
                  setAdding(true);
                }}
              >
                Add Template
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {adding ? (
        <Dialog
          title="Add Template"
          onClose={() => setAdding(false)}
          actions={
            <>
              <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void add()}>
                Save
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAdding(false)}>
                Cancel
              </button>
            </>
          }
        >
          <SelectField
            label="Order Type"
            value={orderType}
            hint="The order form wording for this type is printed on the delivery ticket."
            options={[{ value: "", label: "All order types" }, ...(types.data ?? []).filter((item) => item.active).map((item) => ({ value: item.code, label: item.label }))]}
            onChange={(event) => setOrderType(event.target.value)}
          />
        </Dialog>
      ) : null}
    </>
  );
}
