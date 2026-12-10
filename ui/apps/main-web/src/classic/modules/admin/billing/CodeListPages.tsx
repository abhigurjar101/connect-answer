import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  Card,
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  TextArea,
  TextField,
  useClassicAccess,
  useGridQuery,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { activeLabel, formatDate, GridButtons, useAdminAction, useTenantId } from "../shared";
import {
  allCodes,
  fetchHcpcs,
  fetchIcd,
  listLabel,
  listOptions,
  saveHcpcs,
  saveIcd,
  savePostingCode,
  useOwnerLists,
  type HcpcsEntry,
  type IcdEntry,
  type PostingCode,
} from "./api";

/**
 * The old code tables of Billing Setup: HCPCS / CPT Code, ICD-10 Code and Transaction Code
 * Setup. HCPCS and ICD-10 codes come from the loaded code files plus the codes the
 * organization adds by hand; a load never removes a code added by hand. Transaction codes are
 * the organization's posting codes with their adjustment group, payment type and allowed CAS
 * codes.
 */

const STATUS_FILTER = { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] };

function statusColumn<T extends { active: boolean }>(): GridColumn<T> {
  return {
    id: "status",
    header: "Status",
    sortable: false,
    value: (row) => activeLabel(row.active),
    cell: (row) => <StatusChip status={activeLabel(row.active)} />,
    filter: STATUS_FILTER,
    width: 100,
  };
}

function statusParam(filter: string | undefined): string | undefined {
  if (filter === "Active") return "active";
  if (filter === "Inactive") return "inactive";
  return undefined;
}

function SaveButtons({ editing, busy, onSave, onClose }: { editing: boolean; busy: boolean; onSave: () => void; onClose: () => void }) {
  return (
    <>
      <button type="button" className="cc-btn" disabled={busy} onClick={onSave}>
        {editing ? "Update" : "Save"}
      </button>
      <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
        Cancel
      </button>
    </>
  );
}

/* ---------- HCPCS / CPT Code ---------- */

export function HcpcsCodePage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const lists = useOwnerLists(tenantId, "reference");
  const { query, onQueryChange } = useGridQuery();
  const [editing, setEditing] = useState<HcpcsEntry | "new" | null>(null);
  const canWrite = access.canWrite("reference.lists.change");
  const filters = query.filters;
  const page = useQuery({
    queryKey: ["classic", "admin", "hcpcs", tenantId, filters, query.offset, query.limit],
    queryFn: () =>
      fetchHcpcs(tenantId, {
        code: filters.code || undefined,
        q: filters.description || undefined,
        status: statusParam(filters.status) as "active" | "inactive" | undefined,
        penalty: filters.penalty === "Yes" ? true : filters.penalty === "No" ? false : undefined,
        offset: query.offset,
        limit: Math.min(query.limit, 200),
      }),
  });
  const columns: GridColumn<HcpcsEntry>[] = [
    statusColumn<HcpcsEntry>(),
    {
      id: "penalty",
      header: "Penalty Code",
      sortable: false,
      value: (row) => (row.penalty ? "Yes" : "No"),
      filter: { options: [{ value: "Yes", label: "Yes" }, { value: "No", label: "No" }] },
    },
    { id: "code", header: "HCPCS", sortable: false },
    { id: "description", header: "Description", sortable: false, value: (row) => row.short_description },
    { id: "legacy", header: "Legacy Id", sortable: false, filter: false, value: (row) => row.legacy_code, hidden: true },
    { id: "category", header: "Category", sortable: false, filter: false, value: (row) => listLabel(lists.data, "hcpcs_category", row.category) },
    { id: "type", header: "Type", sortable: false, filter: false, value: (row) => listLabel(lists.data, "hcpcs_type", row.kind) },
    { id: "by", header: "Created By", sortable: false, filter: false, value: (row) => (row.by_hand ? "Organization" : "Code file") },
    { id: "on", header: "Created On", sortable: false, filter: false, value: (row) => formatDate(row.created_at) },
  ];
  return (
    <div className="ca-admin-page">
      <DataGrid
        label="HCPCS / CPT Code"
        columns={columns}
        rows={page.data?.codes ?? []}
        total={page.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={page.isPending}
        error={page.error ? <LoadState error={page.error} /> : undefined}
        rowKey={(row) => row.code}
        onRowClick={canWrite ? setEditing : undefined}
        storageKey="admin.hcpcsCodes"
        exportName="hcpcs-codes"
        toolbar={
          canWrite ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add HCPCS / CPT Code
              </button>
            </GridButtons>
          ) : null
        }
      />
      {editing ? <HcpcsDialog entry={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </div>
  );
}

function HcpcsDialog({ entry, onClose }: { entry: HcpcsEntry | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const lists = useOwnerLists(tenantId, "reference");
  const { run, busy } = useAdminAction();
  const [penalty, setPenalty] = useState(entry?.penalty ?? false);
  const [code, setCode] = useState(entry?.code ?? "");
  const [description, setDescription] = useState(entry?.short_description ?? "");
  const [category, setCategory] = useState(entry?.category ?? "");
  const [kind, setKind] = useState(entry?.kind ?? "");
  const [legacy, setLegacy] = useState(entry?.legacy_code ?? "");
  const [long, setLong] = useState(entry?.long_description ?? "");
  const [active, setActive] = useState(entry?.active ?? true);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = async () => {
    const found: Record<string, string> = {};
    const clean = code.trim().toUpperCase();
    if (!clean) found.code = "HCPCS Code is Required";
    else if (!/^[A-Z0-9]{5}$/.test(clean)) found.code = "HCPCS Code is five letters or digits";
    if (!description.trim()) found.description = "Description is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    await run(
      () =>
        saveHcpcs(tenantId, clean, {
          short_description: description.trim(),
          long_description: long.trim(),
          penalty,
          category,
          kind,
          legacy_code: legacy.trim(),
          active,
        }),
      entry ? "HCPCS Code updated successfully." : "HCPCS Code added successfully.",
      { refresh: [["classic", "admin", "hcpcs", tenantId]], after: onClose },
    );
  };
  return (
    <Dialog title="HCPCS Code Management" onClose={onClose} width={760} actions={<SaveButtons editing={Boolean(entry)} busy={busy} onSave={() => void save()} onClose={onClose} />}>
      <FormGrid>
        <Checkbox label="Use as Penalty Code" checked={penalty} onChange={(e) => setPenalty(e.target.checked)} />
        <TextField label="HCPCS Code" required maxLength={5} disabled={Boolean(entry)} value={code} onChange={(e) => setCode(e.target.value)} error={errors.code} />
        <TextField label="Description" placeholder="Description" required maxLength={400} value={description} onChange={(e) => setDescription(e.target.value)} error={errors.description} />
        <SelectField label="Category" options={listOptions(lists.data, "hcpcs_category")} placeholder="Select" value={category} onChange={(e) => setCategory(e.target.value)} />
        <SelectField label="Type" options={listOptions(lists.data, "hcpcs_type")} placeholder="Select" value={kind} onChange={(e) => setKind(e.target.value)} />
        <TextField label="Legacy ID" placeholder="Legacy ID" maxLength={120} value={legacy} onChange={(e) => setLegacy(e.target.value)} />
        {entry ? <Checkbox label="Active" checked={active} onChange={(e) => setActive(e.target.checked)} /> : null}
      </FormGrid>
      <TextArea label="Long Description" placeholder="Long Description" maxLength={2000} value={long} onChange={(e) => setLong(e.target.value)} />
    </Dialog>
  );
}

/* ---------- ICD-10 Code ---------- */

export function Icd10Page() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const lists = useOwnerLists(tenantId, "reference");
  const { query, onQueryChange } = useGridQuery();
  const [codeText, setCodeText] = useState("");
  const [descriptionText, setDescriptionText] = useState("");
  const [editing, setEditing] = useState<IcdEntry | "new" | null>(null);
  const canWrite = access.canWrite("reference.lists.change");
  const code = (codeText || query.filters.code || "").trim();
  const q = (descriptionText || query.filters.description || "").trim();
  const status = statusParam(query.filters.status);
  const page = useQuery({
    queryKey: ["classic", "admin", "icd", tenantId, code, q, status, query.offset, query.limit],
    queryFn: () => fetchIcd(tenantId, { code: code || undefined, q: q || undefined, status: status as "active" | "inactive" | undefined, offset: query.offset, limit: Math.min(query.limit, 200) }),
  });
  const columns: GridColumn<IcdEntry>[] = [
    statusColumn<IcdEntry>(),
    { id: "code", header: "ICD-10 Code", sortable: false },
    { id: "category", header: "Category", sortable: false, filter: false, value: (row) => listLabel(lists.data, "icd_category", row.category) },
    { id: "description", header: "System Description", sortable: false },
    { id: "start", header: "Start Date", sortable: false, filter: false, value: (row) => formatDate(row.starts_on) },
    { id: "end", header: "End Date", sortable: false, filter: false, value: (row) => formatDate(row.ends_on) },
    { id: "on", header: "Created On", sortable: false, filter: false, value: (row) => formatDate(row.created_at) },
  ];
  return (
    <div className="ca-admin-page">
      <Card>
        <FormGrid>
          <TextField label="ICD-10 Code" value={codeText} onChange={(e) => setCodeText(e.target.value)} />
          <TextField label="System Description" value={descriptionText} onChange={(e) => setDescriptionText(e.target.value)} />
          <div className="ca-admin-actions">
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setCodeText("");
                setDescriptionText("");
              }}
            >
              Clear
            </button>
          </div>
        </FormGrid>
      </Card>
      <DataGrid
        label="ICD-10 Code"
        columns={columns}
        rows={page.data?.codes ?? []}
        total={page.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={page.isPending}
        error={page.error ? <LoadState error={page.error} /> : undefined}
        rowKey={(row) => row.code}
        onRowClick={canWrite ? setEditing : undefined}
        storageKey="admin.icdCodes"
        exportName="icd-10-codes"
        toolbar={
          canWrite ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add ICD-10 Code
              </button>
            </GridButtons>
          ) : null
        }
      />
      {editing ? <IcdDialog entry={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </div>
  );
}

function IcdDialog({ entry, onClose }: { entry: IcdEntry | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const lists = useOwnerLists(tenantId, "reference");
  const { run, busy } = useAdminAction();
  const [code, setCode] = useState(entry?.code ?? "");
  const [category, setCategory] = useState(entry?.category ?? "");
  const [description, setDescription] = useState(entry?.description ?? "");
  const [userDescription, setUserDescription] = useState(entry?.user_description ?? "");
  const [billable, setBillable] = useState(entry?.billable ?? true);
  const [starts, setStarts] = useState(entry?.starts_on ?? "");
  const [ends, setEnds] = useState(entry?.ends_on ?? "");
  const [active, setActive] = useState(entry?.active ?? true);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = async () => {
    const found: Record<string, string> = {};
    const clean = code.trim().toUpperCase();
    if (!clean) found.code = "ICD-10 Code is Required";
    if (!description.trim()) found.description = "System Description is Required";
    if (starts && ends && ends < starts) found.ends = "End Date must be after Start Date";
    setErrors(found);
    if (Object.keys(found).length) return;
    await run(
      () =>
        saveIcd(tenantId, clean, {
          description: description.trim(),
          billable,
          category,
          user_description: userDescription.trim(),
          starts_on: starts || null,
          ends_on: ends || null,
          active,
        }),
      entry ? "ICD-10 Code updated successfully." : "ICD-10 Code added successfully.",
      { refresh: [["classic", "admin", "icd", tenantId]], after: onClose },
    );
  };
  return (
    <Dialog title="ICD-10 Management" onClose={onClose} width={760} actions={<SaveButtons editing={Boolean(entry)} busy={busy} onSave={() => void save()} onClose={onClose} />}>
      <FormGrid>
        <TextField label="ICD-10 Code" required maxLength={10} disabled={Boolean(entry)} value={code} onChange={(e) => setCode(e.target.value)} error={errors.code} />
        <SelectField label="Category" options={listOptions(lists.data, "icd_category")} placeholder="Select" value={category} onChange={(e) => setCategory(e.target.value)} />
        <TextField label="System Description" required maxLength={400} value={description} onChange={(e) => setDescription(e.target.value)} error={errors.description} />
        <TextField label="User Description" maxLength={400} value={userDescription} onChange={(e) => setUserDescription(e.target.value)} />
        <Checkbox label="Billable" checked={billable} onChange={(e) => setBillable(e.target.checked)} />
        <DateField label="Start Date" value={starts} onChange={(e) => setStarts(e.target.value)} />
        <DateField label="End Date" value={ends} onChange={(e) => setEnds(e.target.value)} error={errors.ends} />
        {entry ? <Checkbox label="Active" checked={active} onChange={(e) => setActive(e.target.checked)} /> : null}
      </FormGrid>
    </Dialog>
  );
}

/* ---------- Transaction Code Setup ---------- */

/** The claim adjustment group codes (X12 CAS01). */
const GROUPS = [
  { value: "CO", label: "CO - Contractual Obligations" },
  { value: "PR", label: "PR - Patient Responsibility" },
  { value: "OA", label: "OA - Other Adjustments" },
  { value: "PI", label: "PI - Payer Initiated Reductions" },
  { value: "CR", label: "CR - Corrections and Reversals" },
];

export function TransactionCodePage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const lists = useOwnerLists(tenantId, "billing");
  const [editing, setEditing] = useState<PostingCode | "new" | null>(null);
  const canWrite = access.canWrite("billing.settings.change");
  const codes = useQuery({
    queryKey: ["classic", "admin", "posting-codes", tenantId],
    queryFn: () => allCodes(tenantId, "posting"),
  });
  const columns: GridColumn<PostingCode>[] = [
    statusColumn<PostingCode>(),
    { id: "code", header: "Code" },
    { id: "description", header: "Desription" },
    { id: "payment_type", header: "Payment Type", value: (row) => listLabel(lists.data, "payment_type", row.setup?.payment_type) },
    { id: "group", header: "Adjustment Group Type", value: (row) => row.setup?.group_code ?? "" },
    { id: "cas", header: "Allowed CAS", value: (row) => (row.setup?.allowed_cas ?? []).join(", ") },
    { id: "default", header: "Default Reason", value: (row) => (row.setup?.default_reason ? "Yes" : ""), hidden: true },
  ];
  return (
    <div className="ca-admin-page">
      <LoadState loading={codes.isPending} error={codes.error} onRetry={() => void codes.refetch()}>
        <DataGrid
          label="Transaction Code Setup"
          columns={columns}
          rows={codes.data?.codes ?? []}
          rowKey={(row) => row.code}
          onRowClick={canWrite ? setEditing : undefined}
          storageKey="admin.transactionCodes"
          exportName="transaction-codes"
          toolbar={
            canWrite ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                  Add Transaction Code Setup
                </button>
              </GridButtons>
            ) : null
          }
        />
      </LoadState>
      {editing ? <PostingCodeDialog entry={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </div>
  );
}

function PostingCodeDialog({ entry, onClose }: { entry: PostingCode | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const lists = useOwnerLists(tenantId, "billing");
  const carc = useQuery({
    queryKey: ["classic", "admin", "carc-codes", tenantId],
    queryFn: () => allCodes(tenantId, "carc"),
  });
  const { run, busy } = useAdminAction();
  const [defaultReason, setDefaultReason] = useState(entry?.setup?.default_reason ?? false);
  const [code, setCode] = useState(entry?.code ?? "");
  const [description, setDescription] = useState(entry?.description ?? "");
  const [group, setGroup] = useState(entry?.setup?.group_code ?? "");
  const [paymentType, setPaymentType] = useState(entry?.setup?.payment_type ?? "");
  const [allowed, setAllowed] = useState<string[]>(entry?.setup?.allowed_cas ?? []);
  const [adding, setAdding] = useState("");
  const [active, setActive] = useState(entry?.active ?? true);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const casOptions = (carc.data?.codes ?? [])
    .filter((item) => item.active && !allowed.includes(item.code))
    .map((item) => ({ value: item.code, label: `${item.code} - ${item.description}` }));
  const save = async () => {
    const found: Record<string, string> = {};
    const clean = code.trim().toUpperCase();
    if (!clean) found.code = "Code is Required";
    if (!description.trim()) found.description = "Description is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    await run(
      () =>
        savePostingCode(tenantId, clean, {
          description: description.trim(),
          active,
          setup: { group_code: group, payment_type: paymentType, allowed_cas: allowed, default_reason: defaultReason },
        }),
      entry ? "Transaction Code updated successfully." : "Transaction Code added successfully.",
      { refresh: [["classic", "admin", "posting-codes", tenantId]], after: onClose },
    );
  };
  return (
    <Dialog title="Transaction Code Setup" onClose={onClose} width={760} actions={<SaveButtons editing={Boolean(entry)} busy={busy} onSave={() => void save()} onClose={onClose} />}>
      <FormGrid>
        <Checkbox label="Default Reason" checked={defaultReason} onChange={(e) => setDefaultReason(e.target.checked)} />
        <TextField label="Code" required maxLength={20} disabled={Boolean(entry)} value={code} onChange={(e) => setCode(e.target.value)} error={errors.code} />
        <TextField label="Description" required maxLength={1000} value={description} onChange={(e) => setDescription(e.target.value)} error={errors.description} />
        <SelectField label="Adjustment Group" options={GROUPS} placeholder="Select" value={group} onChange={(e) => setGroup(e.target.value)} />
        <SelectField label="Payment Type" options={listOptions(lists.data, "payment_type")} placeholder="Select" value={paymentType} onChange={(e) => setPaymentType(e.target.value)} />
        <SelectField
          label="Allowed CAS"
          options={casOptions}
          placeholder="Select"
          value={adding}
          onChange={(e) => {
            const picked = e.target.value;
            if (picked) setAllowed((current) => (current.length < 50 ? [...current, picked] : current));
            setAdding("");
          }}
          hint={carc.data && !carc.data.codes.length ? "Load the CARC codes under Code Lists first." : undefined}
        />
        {entry ? <Checkbox label="Active" checked={active} onChange={(e) => setActive(e.target.checked)} /> : null}
      </FormGrid>
      {allowed.length ? (
        <div className="ca-admin-actions" aria-label="Allowed CAS codes">
          {allowed.map((item) => (
            <button
              key={item}
              type="button"
              className="cc-btn cc-btn-stroked"
              title={`Remove ${item}`}
              onClick={() => setAllowed((current) => current.filter((value) => value !== item))}
            >
              {item} ×
            </button>
          ))}
        </div>
      ) : null}
    </Dialog>
  );
}
