import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { assignBatch, BATCH_STATUS, fetchBatches, fetchClaim, fetchClaims, saveBatch, sendBatch, type Batch, type Claim } from "../../../features/billing/api";
import { downloadEdiFile, saveText } from "../../../features/billing/ediApi";
import { messageOf } from "../../../lib/api";
import {
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  SelectField,
  StatusChip,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useClassicToast,
  useGridQuery,
  type GridColumn,
} from "../../components";
import { claimColumns, useClaimLookups } from "./columns";
import { ClaimLink, money, useChosen, useContacts, usePayers, usePeople, usDate, useTenantId } from "./shared";

/**
 * The old Batch Claim pages: the list of claim batches, and "Add Batch Claim" (the batch
 * form with its claims). "Save" keeps the batch to send later; "Submit Batch" sends its
 * claims together through the clearinghouse. A saved batch opens again for changes.
 */

/** Downloads the claim file sent for the batch. */
function EdiDownload({ batch }: { batch: Batch }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const fileId = batch.edi_file_id;
  if (!fileId) return null;
  const download = async () => {
    try {
      const found = await downloadEdiFile(tenantId, fileId);
      saveText(found.file.name, found.content);
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };
  return (
    <button
      type="button"
      className="cc-btn cc-btn-stroked"
      onClick={(event) => {
        event.stopPropagation();
        void download();
      }}
    >
      Download
    </button>
  );
}

function BatchClaims({ batch, onClose, onChanged }: { batch: Batch; onClose: () => void; onChanged: () => void }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const people = usePeople();
  const [assignee, setAssignee] = useState(batch.assigned_to ?? "");
  const [busy, setBusy] = useState(false);
  const assign = async () => {
    setBusy(true);
    try {
      await assignBatch(tenantId, batch.id, assignee || null);
      toast.success("Batch assigned.");
      onChanged();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  const claims = useQuery({
    queryKey: ["classic", "billing", "batch-claims", tenantId, batch.id],
    retry: false,
    queryFn: () => Promise.all(batch.claim_ids.map((id) => fetchClaim(tenantId, id).then((found) => found.claim).catch(() => null))),
  });
  return (
    <Dialog
      title={`Batch ${batch.number}`}
      onClose={onClose}
      width={640}
      actions={
        <>
          {access.canWrite("billing.claims.submit") ? (
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy || assignee === (batch.assigned_to ?? "")} onClick={() => void assign()}>
              Assign
            </button>
          ) : null}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <dl className="cb-summary">
        <div><dt>Batch Status</dt><dd>{BATCH_STATUS[batch.status] ?? batch.status}</dd></div>
        <div><dt>Batch Type</dt><dd>{batch.clearinghouse}</dd></div>
        <div><dt>Group Control No</dt><dd>{batch.reference}</dd></div>
        <div><dt>Transaction Control No</dt><dd>{batch.control_number}</dd></div>
        <div><dt>Total($)</dt><dd>{money(batch.total_cents)}</dd></div>
        <div><dt>Submitted By</dt><dd>{people.name(batch.submitted_by)} {usDate(batch.submitted_at)}</dd></div>
      </dl>
      {batch.description ? <p>{batch.description}</p> : null}
      {batch.message ? <p>{batch.message}</p> : null}
      <SelectField
        label="Assign To"
        options={people.options}
        placeholder="Nobody"
        value={assignee}
        disabled={!access.canWrite("billing.claims.submit")}
        onChange={(event) => setAssignee(event.target.value)}
      />
      <table className="cb-lines">
        <thead>
          <tr>
            <th>Claim No</th>
            <th>Claim Status</th>
            <th className="cb-num">Charge($)</th>
          </tr>
        </thead>
        <tbody>
          {(claims.data ?? []).map((claim, index) =>
            claim ? (
              <tr key={claim.id}>
                <td><ClaimLink id={claim.id} number={claim.number} /></td>
                <td>{claim.status}</td>
                <td className="cb-num">{money(claim.total_cents, claim.currency)}</td>
              </tr>
            ) : (
              <tr key={index}>
                <td colSpan={3}>A claim you may not see</td>
              </tr>
            ),
          )}
        </tbody>
      </table>
    </Dialog>
  );
}

/** The old "search batch claim" popup: claims ready to send, to add to the batch. */
function ClaimPicker({ already, onAdd, onClose }: { already: string[]; onAdd: (claims: Claim[]) => void; onClose: () => void }) {
  const tenantId = useTenantId();
  const chosen = useChosen();
  const ready = useQuery({ queryKey: ["classic", "billing", "claims", tenantId, "ready"], retry: false, queryFn: () => fetchClaims(tenantId, { status: "ready", limit: 200 }) });
  const rows = (ready.data?.rows ?? []).filter((row) => !already.includes(row.id));
  const look = useClaimLookups(rows);
  return (
    <Dialog
      title="Claim"
      onClose={onClose}
      width={980}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!chosen.ids.length} onClick={() => onAdd(rows.filter((row) => chosen.has(row.id)))}>
            Add
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <DataGrid
        label="Claims ready to send"
        columns={claimColumns(look, chosen)}
        rows={rows}
        loading={ready.isPending}
        error={ready.error ? messageOf(ready.error) : undefined}
        rowKey={(row) => row.id}
        defaultPageSize={10}
      />
    </Dialog>
  );
}

function AddBatch({ batch, onDone, onCancel }: { batch?: Batch; onDone: () => void; onCancel: () => void }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const people = usePeople();
  const [claims, setClaims] = useState<Claim[]>([]);
  const [description, setDescription] = useState(batch?.description ?? "");
  const [assignee, setAssignee] = useState(batch?.assigned_to ?? "");
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const contacts = useContacts(claims.map((row) => row.contact_id));
  const payers = usePayers();
  const saved = useQuery({
    queryKey: ["classic", "billing", "batch-claims", tenantId, batch?.id],
    enabled: Boolean(batch),
    retry: false,
    queryFn: () => Promise.all((batch?.claim_ids ?? []).map((id) => fetchClaim(tenantId, id).then((found) => found.claim).catch(() => null))),
  });
  const [loaded, setLoaded] = useState(!batch);
  if (!loaded && saved.data) {
    setLoaded(true);
    setClaims(saved.data.filter((claim): claim is Claim => claim !== null));
  }

  const keep = async (): Promise<Batch> => saveBatch(tenantId, { claim_ids: claims.map((row) => row.id), description, assigned_to: assignee || null }, batch?.id);

  const save = async () => {
    setBusy(true);
    try {
      const kept = await keep();
      toast.success(`Batch ${kept.number} saved.`);
      onDone();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const submit = async () => {
    setBusy(true);
    try {
      const kept = await keep();
      const sent = await sendBatch(tenantId, kept.id);
      const count = claims.length - sent.problems.length;
      if (count > 0) toast.success(`Batch submitted: ${count} claim(s) sent.`);
      if (sent.problems.length) toast.error(sent.problems.join(" "));
      else onDone();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const columns: GridColumn<Claim>[] = [
    { id: "patient", header: "Patient Name", value: (row) => contacts.name(row.contact_id) },
    { id: "number", header: "Claim No", cell: (row) => <ClaimLink id={row.id} number={row.number} /> },
    { id: "payer", header: "Insurance", value: (row) => payers.name(row.payer_id) },
    { id: "total", header: "Charge($)", align: "right", value: (row) => row.total_cents, cell: (row) => money(row.total_cents, row.currency) },
    {
      id: "remove",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setClaims(claims.filter((item) => item.id !== row.id))}>
          Remove
        </button>
      ),
    },
  ];

  return (
    <section className="cc-card" aria-label="Batch Claim">
      <div className="cc-card-head">
        <span>Batch Claim</span>
      </div>
      <div className="cc-card-body">
        <FormGrid>
          <TextField label="Batch ID" disabled value={batch?.id ?? ""} placeholder="Given when saved" />
          <TextField label="Batch No" disabled value={batch?.number ?? ""} placeholder="Given when saved" />
          <SelectField
            label="Status"
            disabled
            options={Object.entries(BATCH_STATUS).map(([value, label]) => ({ value, label }))}
            placeholder="New"
            value={batch?.status ?? ""}
            onChange={() => undefined}
          />
          <DateField label="Batch Date" disabled value={(batch?.created_at ?? new Date().toISOString()).slice(0, 10)} />
          <SelectField label="Assigned to" options={people.options} placeholder="Nobody" value={assignee} onChange={(event) => setAssignee(event.target.value)} />
          <TextField label="Submited By" disabled value={people.name(batch?.submitted_by)} />
          <DateField label="Submited Date" disabled value={batch?.submitted_at?.slice(0, 10) ?? ""} />
          <TextField label="Created By" disabled value={people.name(batch?.created_by)} />
          <DateField label="Created Date" disabled value={batch?.created_at.slice(0, 10) ?? ""} />
          <TextField label="Updated By" disabled value={people.name(batch?.updated_by)} />
          <DateField label="Updated Date" disabled value={batch?.updated_at?.slice(0, 10) ?? ""} />
        </FormGrid>
        <TextArea label="Description" maxLength={500} value={description} onChange={(event) => setDescription(event.target.value)} />
        <h3 className="cb-section">
          Claim{" "}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setPicking(true)}>
            Add Claim
          </button>
        </h3>
        <DataGrid label="Batch claims" columns={columns} rows={claims} rowKey={(row) => row.id} defaultPageSize={10} emptyText="No claims added." />
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !claims.length} onClick={() => void submit()}>
            Submit Batch
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" disabled={busy || !claims.length} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </div>
      {picking ? (
        <ClaimPicker
          already={claims.map((row) => row.id)}
          onClose={() => setPicking(false)}
          onAdd={(added) => {
            setClaims([...claims, ...added]);
            setPicking(false);
          }}
        />
      ) : null}
    </section>
  );
}

export function BatchClaim() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const { query, onQueryChange } = useGridQuery();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Batch | null>(null);
  const [open, setOpen] = useState<Batch | null>(null);
  const people = usePeople();
  const batches = useQuery({
    queryKey: ["classic", "billing", "batches", tenantId, query.offset, query.limit],
    retry: false,
    queryFn: () => fetchBatches(tenantId, { offset: query.offset, limit: query.limit }),
  });
  const canAdd = access.canWrite("billing.claims.submit");
  const header = useMemo(
    () => ({
      actions:
        canAdd && !adding && !editing ? (
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => setAdding(true)}>
            Add Batch Claim
          </button>
        ) : undefined,
    }),
    [canAdd, adding, editing],
  );
  useClassicHeader(header);

  const columns: GridColumn<Batch>[] = [
    { id: "id", header: "Batch Id", hidden: true },
    { id: "number", header: "Batch No" },
    { id: "clearinghouse", header: "Batch Type" },
    { id: "status", header: "Batch Status", value: (row) => BATCH_STATUS[row.status] ?? row.status, cell: (row) => <StatusChip status={row.status} label={BATCH_STATUS[row.status] ?? row.status} /> },
    { id: "assign", header: "Assign To", value: (row) => people.name(row.assigned_to) },
    { id: "reference", header: "Group Control No" },
    { id: "message", header: "Errors" },
    { id: "tcn", header: "Transaction Control No", value: (row) => row.control_number ?? "" },
    { id: "created_at", header: "Batch Date", value: (row) => usDate(row.created_at) },
    { id: "claims", header: "No. of Claim", align: "right", value: (row) => row.claim_ids.length },
    { id: "total", header: "Total($)", align: "right", value: (row) => row.total_cents, cell: (row) => money(row.total_cents) },
    { id: "created_by", header: "Created By", hidden: true, value: (row) => people.name(row.created_by) },
    { id: "submitted_by", header: "Submitted By", hidden: true, value: (row) => people.name(row.submitted_by) },
    { id: "edi", header: "EDI Download", hidden: true, sortable: false, filter: false, value: (row) => (row.edi_file_id ? "Yes" : ""), cell: (row) => <EdiDownload batch={row} /> },
  ];

  if (adding || editing) {
    return (
      <AddBatch
        batch={editing ?? undefined}
        onCancel={() => {
          setAdding(false);
          setEditing(null);
        }}
        onDone={() => {
          setAdding(false);
          setEditing(null);
          void batches.refetch();
        }}
      />
    );
  }
  return (
    <>
      <DataGrid
        label="Batch Claim"
        columns={columns}
        rows={batches.data?.rows ?? []}
        total={batches.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={batches.isPending}
        error={batches.error ? messageOf(batches.error) : undefined}
        rowKey={(row) => row.id}
        onRowClick={(row) => (row.status === "draft" && canAdd ? setEditing(row) : setOpen(row))}
        storageKey="billing-batch-claim"
        exportName="batch-claim"
      />
      {open ? (
        <BatchClaims
          batch={open}
          onClose={() => setOpen(null)}
          onChanged={() => {
            setOpen(null);
            void batches.refetch();
          }}
        />
      ) : null}
    </>
  );
}
