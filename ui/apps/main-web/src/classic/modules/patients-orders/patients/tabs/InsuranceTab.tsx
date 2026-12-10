import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, PlusCircle } from "lucide-react";
import { useState, type ReactNode } from "react";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import type { Contact } from "../../../../../features/contacts/api";
import {
  addPhoneResult,
  addPolicy,
  endPolicy,
  fetchEligibility,
  fetchPayers,
  fetchPolicies,
  noPolicy,
  policyInput,
  savePolicy,
  setPolicyActive,
  type Eligibility,
  type Policy,
  type PolicyInput,
} from "../../../../../features/coverage/api";
import { runCheck } from "../../../../../features/eligibility/api";
import { messageOf } from "../../../../../lib/api";
import {
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  TextField,
  US_STATES,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../../components";
import { mdy, mdyTime, money, todayIso } from "../../shared/format";
import { digits, LEVEL_LABEL, usePatientLists } from "../common";
import { ssnText } from "../extras";

/**
 * The old Insurance Information tab: "Active Policy" (with Add Insurance Information),
 * "Inactive Policy" and "Pending Policy" panels, each a grid of the patient's policies.
 * Opening a policy shows the add/edit form (insurance, insured, employer) with the
 * eligibility results and the patient-responsible table under it. The insured's SSN is kept
 * sealed with the policy like its other details.
 */

export type PolicyGroup = "active" | "inactive" | "pending";

/** Which panel a policy sits in, as the old tab grouped them. */
export function groupOf(policy: Policy, today = todayIso()): PolicyGroup {
  if (!policy.active || (policy.ends && policy.ends < today)) return "inactive";
  if (policy.starts && policy.starts > today) return "pending";
  return "active";
}

function Panel({ title, count, open: start, action, children }: { title: string; count: number; open: boolean; action?: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(start);
  return (
    <section className="po-panel" aria-label={title}>
      <div className="po-panel-head" style={{ display: "flex" }}>
        <button type="button" className="po-link" style={{ color: "inherit", textDecoration: "none", display: "inline-flex", alignItems: "center", gap: 6 }} aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
          {title} ({count})
        </button>
        <span style={{ flex: 1 }} />
        {action}
      </div>
      {open ? <div className="po-panel-body">{children}</div> : null}
    </section>
  );
}

function PolicyDialog({ contact, policy, onClose, onSaved }: { contact: Contact; policy: Policy | null; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = usePatientLists();
  const [form, setForm] = useState<PolicyInput>(() => (policy ? policyInput(policy) : { ...noPolicy, starts: todayIso() }));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const set = (change: Partial<PolicyInput>) => setForm((current) => ({ ...current, ...change }));
  const subscriber = form.subscriber ?? {};
  const setSubscriber = (change: Partial<typeof subscriber>) => set({ subscriber: { ...subscriber, ...change } });
  const employer = form.employer ?? {};
  const setEmployer = (change: Partial<typeof employer>) => set({ employer: { ...employer, ...change } });
  const payers = useQuery({
    queryKey: ["classic", "po", "payers", tenant.id],
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: () => fetchPayers(tenant.id, { limit: 500 }),
  });
  const save = useMutation({
    mutationFn: async () => {
      const payer = payers.data?.rows.find((item) => item.payer_id === form.payer_id);
      const body = { ...form, payer_name: payer?.name ?? form.payer_name };
      if (policy) await savePolicy(tenant.id, policy.id, body);
      else await addPolicy(tenant.id, contact.id, body);
    },
    onSuccess: () => {
      toast.success("Insurance information saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const submit = () => {
    const problems: Record<string, string> = {};
    if (!form.level) problems.level = "Insurance Type is required.";
    if (!form.member_id.trim()) problems.member_id = "Policy Number is required.";
    if (!form.payer_id && !form.payer_name?.trim()) problems.payer_id = "Insurance Provider is required.";
    if (form.starts && form.ends && form.ends < form.starts) problems.ends = "End Date must be after Start Date.";
    const ssn = digits(subscriber.ssn ?? "");
    if (form.relationship !== "S" && ssn && ssn.length !== 9) problems.ssn = "SSN must be 9 digits.";
    for (const [key, value] of [
      ["phone", subscriber.phone],
      ["mobile", subscriber.mobile],
      ["employer_phone", employer.phone],
      ["employer_mobile", employer.mobile],
    ] as const) {
      const number = (value ?? "").replace(/\D/g, "");
      if (number && number.length !== 10 && !(number.length === 11 && number.startsWith("1"))) problems[key] = "Enter a 10-digit number.";
    }
    setErrors(problems);
    if (Object.keys(problems).length === 0) save.mutate();
  };
  const self = form.relationship === "S";
  return (
    <Dialog
      title={policy ? "Edit Insurance Information" : "Add Insurance Information"}
      width={900}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={save.isPending} onClick={submit}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Insurance Type" required placeholder="Select" options={lists.optionsOf("insurance_level")} value={form.level} error={errors.level} onChange={(event) => set({ level: event.target.value })} />
        <TextField label="Policy Number" required value={form.member_id} error={errors.member_id} onChange={(event) => set({ member_id: event.target.value })} />
        <SelectField
          label="Insurance Provider"
          required
          placeholder="Select"
          options={(payers.data?.rows ?? []).filter((payer) => payer.active || payer.payer_id === form.payer_id).map((payer) => ({ value: payer.payer_id, label: payer.name }))}
          value={form.payer_id ?? ""}
          error={errors.payer_id}
          onChange={(event) => set({ payer_id: event.target.value })}
        />
        <SelectField label="Relationship" placeholder="Select" options={lists.optionsOf("relationship")} value={form.relationship ?? ""} onChange={(event) => set({ relationship: event.target.value })} />
        <DateField label="Start Date" value={form.starts ?? ""} onChange={(event) => set({ starts: event.target.value })} />
        <DateField label="End Date" value={form.ends ?? ""} error={errors.ends} onChange={(event) => set({ ends: event.target.value })} />
        <TextField label="Group Number" value={form.group_number ?? ""} onChange={(event) => set({ group_number: event.target.value })} />
        <TextField label="Plan Type" value={form.plan_type ?? ""} onChange={(event) => set({ plan_type: event.target.value })} />
        <TextField label="Plan Number" value={form.plan_number ?? ""} onChange={(event) => set({ plan_number: event.target.value })} />
        <TextField label="Plan Name" value={form.plan_name ?? ""} onChange={(event) => set({ plan_name: event.target.value })} />
      </FormGrid>
      <div className="po-section-title">Insured</div>
      {self ? <p className="pt-muted">The patient is the insured.</p> : null}
      <FormGrid>
        <TextField label="Prefix" disabled={self} value={self ? "" : (subscriber.title ?? "")} onChange={(event) => setSubscriber({ title: event.target.value })} />
        <TextField label="First Name" disabled={self} value={self ? contact.first_name : (subscriber.first_name ?? "")} onChange={(event) => setSubscriber({ first_name: event.target.value })} />
        <TextField label="MI" disabled={self} maxLength={45} value={self ? contact.middle_name : (subscriber.middle_name ?? "")} onChange={(event) => setSubscriber({ middle_name: event.target.value })} />
        <TextField label="Last Name" disabled={self} value={self ? contact.last_name : (subscriber.last_name ?? "")} onChange={(event) => setSubscriber({ last_name: event.target.value })} />
        <DateField label="Birth Date" disabled={self} value={self ? contact.dob : (subscriber.dob ?? "")} onChange={(event) => setSubscriber({ dob: event.target.value })} />
        <SelectField label="Gender" placeholder="Select" disabled={self} options={lists.optionsOf("gender")} value={self ? contact.gender : (subscriber.gender ?? "")} onChange={(event) => setSubscriber({ gender: event.target.value })} />
        <TextField label="Address" disabled={self} value={self ? "" : (subscriber.address ?? "")} onChange={(event) => setSubscriber({ address: event.target.value })} />
        <TextField label="Phone" disabled={self} value={self ? "" : (subscriber.phone ?? "")} error={errors.phone} onChange={(event) => setSubscriber({ phone: event.target.value })} />
        <TextField label="Mobile" disabled={self} value={self ? "" : (subscriber.mobile ?? "")} error={errors.mobile} onChange={(event) => setSubscriber({ mobile: event.target.value })} />
        <TextField
          label="SSN"
          inputMode="numeric"
          autoComplete="off"
          disabled={self}
          value={self ? "" : ssnText(subscriber.ssn ?? "")}
          error={errors.ssn}
          onChange={(event) => setSubscriber({ ssn: digits(event.target.value).slice(0, 9) })}
        />
      </FormGrid>
      <div className="po-section-title">Employer</div>
      <FormGrid>
        <TextField label="Name" value={employer.name ?? ""} onChange={(event) => setEmployer({ name: event.target.value })} />
        <TextField label="Mobile" value={employer.mobile ?? ""} error={errors.employer_mobile} onChange={(event) => setEmployer({ mobile: event.target.value })} />
        <TextField label="Phone" value={employer.phone ?? ""} error={errors.employer_phone} onChange={(event) => setEmployer({ phone: event.target.value })} />
        <TextField label="Address 1" value={employer.line1 ?? ""} onChange={(event) => setEmployer({ line1: event.target.value })} />
        <TextField label="Address 2" value={employer.line2 ?? ""} onChange={(event) => setEmployer({ line2: event.target.value })} />
        <TextField label="Zip Code" value={employer.zip ?? ""} onChange={(event) => setEmployer({ zip: event.target.value })} />
        <TextField label="City" value={employer.city ?? ""} onChange={(event) => setEmployer({ city: event.target.value })} />
        <SelectField label="State" placeholder="Select" options={US_STATES.map(([code, name]) => ({ value: code, label: name }))} value={employer.state ?? ""} onChange={(event) => setEmployer({ state: event.target.value })} />
      </FormGrid>
      <TextField label="Notes" value={form.notes ?? ""} onChange={(event) => set({ notes: event.target.value })} />
    </Dialog>
  );
}

function PhoneResultDialog({ policy, onClose, onSaved }: { policy: Policy; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [active, setActive] = useState(true);
  const [spokeTo, setSpokeTo] = useState("");
  const [reference, setReference] = useState("");
  const [date, setDate] = useState(todayIso());
  const [copay, setCopay] = useState("");
  const [coinsurance, setCoinsurance] = useState("");
  const [error, setError] = useState("");
  const save = useMutation({
    mutationFn: () =>
      addPhoneResult(tenant.id, {
        policy_id: policy.id,
        active,
        spoke_to: spokeTo.trim(),
        call_reference: reference.trim(),
        call_date: date,
        copay_cents: copay ? Math.round(Number(copay) * 100) : null,
        coinsurance_percent: coinsurance ? Number(coinsurance) : null,
      }),
    onSuccess: () => {
      toast.success("Eligibility saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Manual Eligibility Check"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn"
            disabled={save.isPending}
            onClick={() => {
              if (!spokeTo.trim() || !reference.trim() || !date) {
                setError("Spoke To, Reference and Call Date are required.");
                return;
              }
              save.mutate();
            }}
          >
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <Checkbox label="Policy Active" checked={active} onChange={(event) => setActive(event.target.checked)} />
        <TextField label="Spoke To" required value={spokeTo} onChange={(event) => setSpokeTo(event.target.value)} />
        <TextField label="Reference" required value={reference} onChange={(event) => setReference(event.target.value)} />
        <DateField label="Call Date" required value={date} onChange={(event) => setDate(event.target.value)} />
        <TextField label="Copay ($)" type="number" value={copay} onChange={(event) => setCopay(event.target.value)} />
        <TextField label="Coinsurance (%)" type="number" value={coinsurance} onChange={(event) => setCoinsurance(event.target.value)} />
      </FormGrid>
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
    </Dialog>
  );
}

const yesNo = (value: boolean | null) => (value === null ? "--" : value ? "Yes" : "No");

/** The old "Patient Responsible (%)" table, from the latest eligibility answer. */
function PatientResponsible({ result }: { result: Eligibility }) {
  const rows: [string, string, string][] = [
    ["Active Coverage", result.in_network === null ? "--" : result.in_network ? "In Network" : "Out of Network", yesNo(result.covered)],
    ["Co-Payment", "", money(result.copay_cents) || "--"],
    ["Co-Insurance", "", result.coinsurance_percent === null ? "--" : `${result.coinsurance_percent}%`],
    ["Deductible (remaining)", "", money(result.deductible_remaining_cents) || "--"],
    ["Out of Pocket (remaining)", "", money(result.out_of_pocket_remaining_cents) || "--"],
  ];
  return (
    <table className="pt-table" aria-label="Patient Responsible (%)">
      <thead>
        <tr>
          <th> Coverage Level </th>
          <th> Benefit </th>
          <th> Network </th>
          <th> Time Period </th>
          <th> Value </th>
        </tr>
      </thead>
      <tbody>
        {rows.map(([benefit, network, value]) => (
          <tr key={benefit}>
            <td>Individual</td>
            <td>{benefit}</td>
            <td>{network || "--"}</td>
            <td>{result.plan_name || "--"}</td>
            <td>{value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function EligibilityPanel({ contact, policies }: { contact: Contact; policies: Policy[] }) {
  const { tenant } = useWorkspace();
  const results = useQuery({
    queryKey: ["classic", "po", "eligibility", tenant.id, contact.id],
    retry: false,
    queryFn: () => fetchEligibility(tenant.id, { contact_id: contact.id, limit: 50 }),
  });
  const policyText = (id: string | null) => {
    const policy = policies.find((item) => item.id === id);
    return policy ? `${LEVEL_LABEL[policy.level] ?? policy.level} - ${policy.payer_name} (${policy.member_id})` : "";
  };
  const columns: GridColumn<Eligibility>[] = [
    { id: "checked_at", header: "Checked On", value: (row) => row.checked_at, cell: (row) => mdyTime(row.checked_at) },
    { id: "policy_id", header: "Policy", value: (row) => policyText(row.policy_id) },
    { id: "source", header: "Source" },
    { id: "status", header: "Status" },
    { id: "covered", header: "Covered", value: (row) => yesNo(row.covered) },
    { id: "plan_name", header: "Plan" },
    { id: "reference", header: "Reference", value: (row) => row.reference || row.call_reference },
  ];
  const latest = results.data?.rows.find((row) => !row.voided);
  return (
    <Panel title="Eligibility" count={results.data?.total ?? 0} open={false}>
      <LoadState loading={results.isPending} error={results.error}>
        <DataGrid label="Eligibility" columns={columns} rows={(results.data?.rows ?? []).filter((row) => !row.voided)} rowKey={(row) => row.id} defaultPageSize={10} />
        {latest ? (
          <>
            <div className="po-section-title">Patient Responsible (%)</div>
            <PatientResponsible result={latest} />
          </>
        ) : null}
      </LoadState>
    </Panel>
  );
}

export function InsuranceTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const client = useQueryClient();
  const [editing, setEditing] = useState<Policy | "new" | null>(null);
  const [phone, setPhone] = useState<Policy | null>(null);
  const key = ["classic", "po", "policies", tenant.id, contact.id];
  const policies = useQuery({
    queryKey: key,
    retry: false,
    queryFn: () => fetchPolicies(tenant.id, { contact_id: contact.id, inactive: true, limit: 100 }),
  });
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po"] });
  const act = useMutation({
    mutationFn: async ({ policy, what }: { policy: Policy; what: "end" | "inactivate" | "activate" | "check" }) => {
      if (what === "end") await endPolicy(tenant.id, policy.id, todayIso());
      else if (what === "check") await runCheck(tenant.id, { contact_id: contact.id, policy_id: policy.id, payer_id: policy.payer_id });
      else await setPolicyActive(tenant.id, policy.id, what === "activate");
    },
    onSuccess: (_found, { what }) => {
      toast.success(what === "check" ? "Eligibility check requested successfully." : "Insurance information saved successfully.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const canChange = access.canWrite("coverage.records.change") && contact.active;
  const columns: GridColumn<Policy>[] = [
    { id: "level", header: "Insurance Type", value: (row) => LEVEL_LABEL[row.level] ?? row.level },
    { id: "payer_name", header: "Insurance Provider" },
    { id: "member_id", header: "Policy Number" },
    { id: "group_number", header: "Group Number" },
    { id: "relationship", header: "Relationship" },
    { id: "starts", header: "Start Date", cell: (row) => mdy(row.starts) },
    { id: "ends", header: "End Date", cell: (row) => mdy(row.ends) },
    { id: "plan_type", header: "Plan Type" },
    { id: "plan_number", header: "Plan Number", hidden: true },
    {
      id: "actions",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <span style={{ display: "inline-flex", gap: 4, flexWrap: "wrap" }}>
          <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setEditing(row)}>
            {canChange ? "Edit" : "View"}
          </button>
          {canChange ? (
            <>
              <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => act.mutate({ policy: row, what: "check" })}>
                Check Eligibility
              </button>
              <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setPhone(row)}>
                Manual Eligibility
              </button>
              {row.active && !row.ends ? (
                <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => act.mutate({ policy: row, what: "end" })}>
                  End Today
                </button>
              ) : null}
              <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => act.mutate({ policy: row, what: row.active ? "inactivate" : "activate" })}>
                {row.active ? "Inactivate" : "Activate"}
              </button>
            </>
          ) : null}
        </span>
      ),
    },
  ];
  const all = policies.data?.rows ?? [];
  const groups: Record<PolicyGroup, Policy[]> = { active: [], inactive: [], pending: [] };
  for (const policy of all) groups[groupOf(policy)].push(policy);
  const grid = (rows: Policy[], label: string) =>
    rows.length ? <DataGrid label={label} columns={columns} rows={rows} rowKey={(row) => row.id} defaultPageSize={10} /> : <span className="po-empty">No records found.</span>;
  return (
    <div>
      <LoadState loading={policies.isPending} error={policies.error} onRetry={() => void policies.refetch()}>
        <Panel
          title="Active Policy"
          count={groups.active.length}
          open
          action={
            canChange ? (
              <button type="button" className="cc-icon-button" aria-label="Add Insurance Information" title="Add Insurance Information" onClick={() => setEditing("new")}>
                <PlusCircle size={20} aria-hidden />
              </button>
            ) : null
          }
        >
          {grid(groups.active, "Active Policy")}
        </Panel>
        {groups.inactive.length ? (
          <Panel title="Inactive Policy" count={groups.inactive.length} open={false}>
            {grid(groups.inactive, "Inactive Policy")}
          </Panel>
        ) : null}
        {groups.pending.length ? (
          <Panel title="Pending Policy" count={groups.pending.length} open={false}>
            {grid(groups.pending, "Pending Policy")}
          </Panel>
        ) : null}
        <EligibilityPanel contact={contact} policies={all} />
      </LoadState>
      {editing ? <PolicyDialog contact={contact} policy={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={refresh} /> : null}
      {phone ? <PhoneResultDialog policy={phone} onClose={() => setPhone(null)} onSaved={refresh} /> : null}
    </div>
  );
}
