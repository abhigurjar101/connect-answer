import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { BATCH_STATUS, decideWriteOffs, fetchBatches, fetchCandidates, proposeWriteOffs, type Candidate, type WriteOffBatch } from "../../../features/billing/workApi";
import { messageOf } from "../../../lib/api";
import {
  Card,
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  SelectField,
  StatusChip,
  TextField,
  useClassicAccess,
  useClassicToast,
  useConfirm,
  type GridColumn,
} from "../../components";
import {
  centsFrom,
  choiceColumn,
  ClaimLink,
  ErrorLine,
  money,
  PatientLink,
  useBranches,
  useChosen,
  useContacts,
  usePayers,
  usePeople,
  usePolicies,
  usDate,
  useTenantId,
} from "./shared";

/**
 * The old Write Off page: the search panel, the balances found with "Bulk Action" (the
 * adjustment code and the total written off), and the batches waiting for approval.
 */

const keyOf = (row: Candidate) => row.claim_id ?? row.charge_id ?? row.contact_id;

/** What the payers adjusted on the balance, of one adjustment code (group and reason, as
 *  "CO-45") or of every code. */
const adjustedOf = (row: Candidate, code: string) => (row.adjustments ?? []).filter((item) => !code || item.code === code).reduce((sum, item) => sum + item.amount_cents, 0);

const optionsOf = (values: string[]) => [...new Set(values.filter(Boolean))].sort().map((value) => ({ value, label: value }));

/** The adjustment codes the old popup offered. */
const ADJUSTMENT_CODES = [
  { value: "Small balance write-off", label: "Small balance write-off" },
  { value: "Bad debt", label: "Bad debt" },
  { value: "Timely filing", label: "Timely filing" },
  { value: "Courtesy adjustment", label: "Courtesy adjustment" },
  { value: "Uncollectible", label: "Uncollectible" },
];

function BulkWriteOff({ rows, onClose, onDone }: { rows: Candidate[]; onClose: () => void; onDone: () => void }) {
  const tenantId = useTenantId();
  const [code, setCode] = useState("");
  const [other, setOther] = useState(false);
  const [otherCode, setOtherCode] = useState("");
  const [error, setError] = useState("");
  const total = rows.reduce((sum, row) => sum + row.owed_cents, 0);
  const save = async () => {
    const reason = other ? otherCode.trim() : code;
    if (!reason) {
      setError("Choose the adjustment code.");
      return;
    }
    try {
      await proposeWriteOffs(tenantId, rows, reason);
      onDone();
    } catch (caught) {
      setError(messageOf(caught));
    }
  };
  return (
    <Dialog
      title="Bulk Action"
      onClose={onClose}
      actions={
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void save()}>
          Save
        </button>
      }
    >
      <SelectField label="Adjustment Code" placeholder="Select" disabled={other} options={ADJUSTMENT_CODES} value={code} onChange={(event) => setCode(event.target.value)} />
      <Checkbox label="Other" checked={other} onChange={(event) => setOther(event.target.checked)} />
      {other ? <TextField label="Other Adjustment Code" required value={otherCode} onChange={(event) => setOtherCode(event.target.value)} /> : null}
      <TextField label="Total WriteOff Amount" disabled value={money(total)} />
      <p>The write-off waits for a person who may approve write-offs.</p>
      <ErrorLine text={error} />
    </Dialog>
  );
}

function Batches() {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const access = useClassicAccess();
  const batches = useQuery({ queryKey: ["classic", "billing", "write-off-batches", tenantId], retry: false, queryFn: () => fetchBatches(tenantId, { limit: 200 }) });
  const decide = async (batch: WriteOffBatch, approve: boolean) => {
    if (!(await confirm({ title: approve ? "Approve" : "Refuse", message: `${approve ? "Approve" : "Refuse"} write-off ${batch.number} of ${money(batch.total_cents, batch.currency)}?`, danger: !approve }))) return;
    try {
      await decideWriteOffs(tenantId, batch.id, approve, "");
      toast.success(approve ? "Write-off approved." : "Write-off refused.");
      void batches.refetch();
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };
  const canDecide = access.canWrite("billing.writeoffs.approve");
  const columns: GridColumn<WriteOffBatch>[] = [
    { id: "number", header: "Batch No" },
    { id: "status", header: "Status", value: (row) => BATCH_STATUS[row.status] ?? row.status, cell: (row) => <StatusChip status={row.status} label={BATCH_STATUS[row.status] ?? row.status} /> },
    { id: "reason", header: "Adjustment Code" },
    { id: "items", header: "No. of Balances", align: "right", value: (row) => row.items.length },
    { id: "total", header: "Write-Off($)", align: "right", value: (row) => row.total_cents, cell: (row) => money(row.total_cents, row.currency) },
    { id: "posted", header: "Posted($)", align: "right", value: (row) => row.posted_cents, cell: (row) => money(row.posted_cents, row.currency) },
    { id: "proposed_at", header: "Created On", value: (row) => usDate(row.proposed_at) },
    { id: "decided_at", header: "Decided On", value: (row) => usDate(row.decided_at) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canDecide && row.status === "proposed" ? (
          <span className="cb-toolbar" style={{ margin: 0 }}>
            <button type="button" className="cc-btn cc-btn-accent" onClick={() => void decide(row, true)}>
              Approve
            </button>
            <button type="button" className="cc-btn cc-btn-warn" onClick={() => void decide(row, false)}>
              Refuse
            </button>
          </span>
        ) : null,
    },
  ];
  return (
    <Card title="Write-Off Batches">
      <DataGrid
        label="Write-Off Batches"
        columns={columns}
        rows={batches.data?.rows ?? []}
        loading={batches.isPending}
        error={batches.error ? messageOf(batches.error) : undefined}
        rowKey={(row) => row.id}
        defaultPageSize={10}
      />
    </Card>
  );
}

export function WriteOffPage() {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const payers = usePayers();
  const people = usePeople();
  const branches = useBranches();
  const chosen = useChosen();
  const [patient, setPatient] = useState("");
  const [dos, setDos] = useState("");
  const [branch, setBranch] = useState("");
  const [doctor, setDoctor] = useState("");
  const [assignee, setAssignee] = useState("");
  const [adjustmentCode, setAdjustmentCode] = useState("");
  const [kind, setKind] = useState<"current" | "adjustment">("current");
  const [payer, setPayer] = useState("");
  const [claimNo, setClaimNo] = useState("");
  const [cpt, setCpt] = useState("");
  const [balance, setBalance] = useState("");
  const [olderThan, setOlderThan] = useState("");
  const [search, setSearch] = useState<{ max_cents?: number; older_than_days?: number } | null>(null);
  const [bulk, setBulk] = useState(false);
  const found = useQuery({
    queryKey: ["classic", "billing", "write-off-candidates", tenantId, search],
    enabled: search !== null,
    retry: false,
    queryFn: () => fetchCandidates(tenantId, search ?? {}),
  });
  const all = found.data?.candidates ?? [];
  const contacts = useContacts(all.map((row) => row.contact_id));
  const policies = usePolicies(all.map((row) => row.contact_id));
  const maxAdjusted = kind === "adjustment" ? centsFrom(balance) : 0;
  const rows = all.filter(
    (row) =>
      (!payer || row.payer_id === payer) &&
      (!claimNo || row.claim_number.toLowerCase().includes(claimNo.toLowerCase())) &&
      (!cpt || row.code.toLowerCase().includes(cpt.toLowerCase())) &&
      (!patient || contacts.name(row.contact_id).toLowerCase().includes(patient.trim().toLowerCase())) &&
      (!dos || row.service_from === dos) &&
      (!branch || row.branch_id === branch) &&
      (!doctor || row.prescriber_name === doctor) &&
      (!assignee || row.assigned_to === assignee) &&
      (!adjustmentCode || (row.adjustments ?? []).some((item) => item.code === adjustmentCode)) &&
      (kind !== "adjustment" || (adjustedOf(row, adjustmentCode) > 0 && (!maxAdjusted || adjustedOf(row, adjustmentCode) <= maxAdjusted))),
  );

  const columns: GridColumn<Candidate>[] = [
    choiceColumn<Candidate>(chosen, keyOf, (row) => `balance ${row.claim_number || row.code}`),
    { id: "patient", header: "Patient Name", value: (row) => contacts.name(row.contact_id), cell: (row) => <PatientLink id={row.contact_id} contacts={contacts} /> },
    { id: "dob", header: "Patient DOB", value: (row) => contacts.dob(row.contact_id) },
    { id: "claim_number", header: "Claim #", cell: (row) => <ClaimLink id={row.claim_id} number={row.claim_number} /> },
    { id: "policy", header: "Policy No", value: (row) => policies.number(row.policy_id, row.contact_id, row.payer_id) },
    { id: "code", header: "Cpt" },
    { id: "insurance", header: "Insurance", value: (row) => payers.name(row.payer_id) },
    { id: "age_days", header: "Days Outstanding", align: "right" },
    { id: "charge", header: "Charge($)", align: "right", hidden: true, value: (row) => row.charge_cents ?? 0, cell: (row) => money(row.charge_cents ?? 0) },
    { id: "allowed", header: "Allowed($)", align: "right", hidden: true, value: (row) => row.allowed_cents ?? null, cell: (row) => money(row.allowed_cents) },
    { id: "paid", header: "Total Paid($)", align: "right", hidden: true, value: (row) => row.paid_cents ?? 0, cell: (row) => money(row.paid_cents ?? 0) },
    {
      id: "adjusted",
      header: "Amount of Adjustment Code($)",
      align: "right",
      hidden: kind !== "adjustment",
      value: (row) => adjustedOf(row, adjustmentCode),
      cell: (row) => money(adjustedOf(row, adjustmentCode)),
    },
    { id: "owed", header: "Current Balance($)", align: "right", value: (row) => row.owed_cents, cell: (row) => money(row.owed_cents) },
    { id: "write_off", header: "Write-Off($)", align: "right", value: (row) => row.owed_cents, cell: (row) => money(row.owed_cents) },
    { id: "new_balance", header: "New Balance($)", align: "right", value: () => 0, cell: () => money(0) },
  ];

  const run = () => {
    const max = kind === "current" ? centsFrom(balance) : 0;
    const days = Number(olderThan);
    setSearch({ ...(max ? { max_cents: max } : {}), ...(days > 0 ? { older_than_days: days } : {}) });
    chosen.clear();
  };
  const clear = () => {
    setPayer("");
    setPatient("");
    setDos("");
    setBranch("");
    setDoctor("");
    setAssignee("");
    setAdjustmentCode("");
    setKind("current");
    setClaimNo("");
    setCpt("");
    setBalance("");
    setOlderThan("");
    setSearch(null);
    chosen.clear();
  };

  return (
    <div>
      <Card title="Search">
        <FormGrid>
          <TextField label="Patient Name" value={patient} onChange={(event) => setPatient(event.target.value)} />
          <SelectField label="Insurance" placeholder="All" options={payers.options} value={payer} onChange={(event) => setPayer(event.target.value)} />
          <DateField label="DOS" value={dos} onChange={(event) => setDos(event.target.value)} />
          <SelectField label="Branch" placeholder="All" options={branches.options} value={branch} onChange={(event) => setBranch(event.target.value)} />
          <SelectField label="Ordering Doctor" placeholder="All" options={optionsOf(all.map((row) => row.prescriber_name ?? ""))} value={doctor} onChange={(event) => setDoctor(event.target.value)} />
          <TextField label="Claim #" value={claimNo} onChange={(event) => setClaimNo(event.target.value)} />
          <TextField label="CPT" value={cpt} onChange={(event) => setCpt(event.target.value)} />
          <SelectField label="Assign To" placeholder="All" options={people.options} value={assignee} onChange={(event) => setAssignee(event.target.value)} />
          <SelectField
            label="Adjustment Code"
            placeholder="All"
            options={optionsOf(all.flatMap((row) => (row.adjustments ?? []).map((item) => item.code)))}
            value={adjustmentCode}
            onChange={(event) => setAdjustmentCode(event.target.value)}
          />
          <TextField label="Balance($)" inputMode="decimal" hint="Balances up to this amount" value={balance} onChange={(event) => setBalance(event.target.value)} />
          <TextField label="Older Than (Days)" inputMode="numeric" value={olderThan} onChange={(event) => setOlderThan(event.target.value)} />
        </FormGrid>
        <div className="cb-radios">
          <label>
            <input type="radio" name="balance-kind" checked={kind === "current"} onChange={() => setKind("current")} /> Current Balance($)
          </label>
          <label>
            <input type="radio" name="balance-kind" checked={kind === "adjustment"} onChange={() => setKind("adjustment")} /> Amount of Adjustment Code
          </label>
        </div>
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" onClick={run}>
            Search
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={clear}>
            Clear
          </button>
        </div>
      </Card>
      {search !== null ? (
        <>
          <DataGrid
            label="Write Off"
            columns={columns}
            rows={rows}
            loading={found.isPending}
            error={found.error ? messageOf(found.error) : undefined}
            rowKey={keyOf}
            storageKey="billing-write-off"
            exportName="write-off"
          />
          {access.canWrite("billing.payments.post") && chosen.ids.length > 0 ? (
            <div className="cb-footer">
              <button type="button" className="cc-btn cc-btn-accent" onClick={() => setBulk(true)}>
                Bulk Action
              </button>
            </div>
          ) : null}
        </>
      ) : null}
      <Batches />
      {bulk ? (
        <BulkWriteOff
          rows={rows.filter((row) => chosen.has(keyOf(row)))}
          onClose={() => setBulk(false)}
          onDone={() => {
            setBulk(false);
            chosen.clear();
            toast.success("Write-off sent for approval.");
            void found.refetch();
          }}
        />
      ) : null}
    </div>
  );
}
