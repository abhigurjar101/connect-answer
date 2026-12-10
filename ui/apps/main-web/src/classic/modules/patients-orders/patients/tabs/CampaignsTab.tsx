import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlusCircle } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import type { Contact } from "../../../../../features/contacts/api";
import { fetchOrders } from "../../../../../features/orders/api";
import {
  CYCLE_STATUS,
  enrol,
  ENROLMENT_STATUS,
  fetchCycles,
  fetchEnrolments,
  fetchPrograms,
  itemText,
  moveEnrolment,
  setNextDate,
  type Cycle,
  type Enrolment,
  type EnrolmentMoveTo,
} from "../../../../../features/resupply/api";
import { messageOf } from "../../../../../lib/api";
import { Checkbox, DataGrid, DateField, Dialog, FormGrid, LoadState, SelectField, TextField, useClassicAccess, useClassicToast, type GridColumn } from "../../../../components";
import { mdy } from "../../shared/format";
import { orderPath } from "../common";

/**
 * The old Campaigns (resupply) tab: "General Information" with the patient's campaign
 * subscriptions (Add Campaign, Update Next Order Date, and the subscription dialog to pause,
 * resume or stop one), the products of each and the resupply order history.
 */

function AddCampaignDialog({ contact, onClose, onSaved }: { contact: Contact; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [programId, setProgramId] = useState("");
  const [orderId, setOrderId] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const programs = useQuery({ queryKey: ["classic", "po", "programs", tenant.id], retry: false, queryFn: () => fetchPrograms(tenant.id, { limit: 200 }) });
  const orders = useQuery({ queryKey: ["classic", "po", "patient-orders", tenant.id, contact.id, "campaign"], retry: false, queryFn: () => fetchOrders(tenant.id, { contact_id: contact.id, limit: 100 }) });
  const program = programs.data?.rows.find((item) => item.id === programId);
  const save = useMutation({
    mutationFn: () => enrol(tenant.id, { program_id: programId, contact_id: contact.id, order_id: orderId || null, codes }),
    onSuccess: () => {
      toast.success("Campaign saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Add Campaign"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!programId || save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Campaign"
          required
          placeholder="Select"
          options={(programs.data?.rows ?? []).filter((item) => item.active).map((item) => ({ value: item.id, label: item.name }))}
          value={programId}
          onChange={(event) => {
            setProgramId(event.target.value);
            setCodes([]);
          }}
        />
        <SelectField label="Order" placeholder="Select" options={(orders.data?.rows ?? []).map((order) => ({ value: order.id, label: order.number }))} value={orderId} onChange={(event) => setOrderId(event.target.value)} />
      </FormGrid>
      {program ? (
        <fieldset style={{ border: 0, padding: 0 }}>
          <legend className="cc-field-label">Products (none chosen means all)</legend>
          {program.items.map((item) => (
            <Checkbox
              key={item.code}
              label={`${itemText(item)} (every ${item.every_days} days)`}
              checked={codes.includes(item.code)}
              onChange={(event) => setCodes(event.target.checked ? [...codes, item.code] : codes.filter((code) => code !== item.code))}
            />
          ))}
        </fieldset>
      ) : null}
    </Dialog>
  );
}

function NextOrderDateDialog({ enrolments, onClose, onSaved }: { enrolments: Enrolment[]; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [enrolmentId, setEnrolmentId] = useState(enrolments[0]?.id ?? "");
  const enrolment = enrolments.find((item) => item.id === enrolmentId);
  const [code, setCode] = useState("");
  const [day, setDay] = useState("");
  const save = useMutation({
    mutationFn: () => setNextDate(tenant.id, enrolmentId, code, day),
    onSuccess: () => {
      toast.success("Next order date saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Next Order Date"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!enrolmentId || !code || !day || save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Campaign" options={enrolments.map((item) => ({ value: item.id, label: `${mdy(item.started_on)} (${ENROLMENT_STATUS[item.status] ?? item.status})` }))} value={enrolmentId} onChange={(event) => setEnrolmentId(event.target.value)} />
        <SelectField label="Product" required placeholder="Select" options={(enrolment?.items ?? []).map((item) => ({ value: item.code, label: item.code }))} value={code} onChange={(event) => setCode(event.target.value)} />
        <DateField label="Next Order Date" required value={day} onChange={(event) => setDay(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

function SubscriptionDialog({ enrolment, programName, onClose, onSaved }: { enrolment: Enrolment; programName: string; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [reason, setReason] = useState("");
  const move = useMutation({
    mutationFn: (to: EnrolmentMoveTo) => moveEnrolment(tenant.id, enrolment.id, to, reason),
    onSuccess: () => {
      toast.success("Subscription saved successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Subscriptions"
      onClose={onClose}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Close
        </button>
      }
    >
      <dl className="po-facts">
        <div>
          <dt>Campaign</dt>
          <dd>{programName}</dd>
        </div>
        <div>
          <dt>Status</dt>
          <dd>{ENROLMENT_STATUS[enrolment.status] ?? enrolment.status}</dd>
        </div>
        <div>
          <dt>Next Due</dt>
          <dd>{mdy(enrolment.next_due_on) || "--"}</dd>
        </div>
      </dl>
      <TextField label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} />
      <div className="po-actions">
        {enrolment.status === "active" ? (
          <button type="button" className="cc-btn cc-btn-stroked" disabled={move.isPending} onClick={() => move.mutate("pause")}>
            Pause
          </button>
        ) : null}
        {enrolment.status === "paused" ? (
          <button type="button" className="cc-btn cc-btn-stroked" disabled={move.isPending} onClick={() => move.mutate("resume")}>
            Resume
          </button>
        ) : null}
        {enrolment.status !== "stopped" ? (
          <button type="button" className="cc-btn cc-btn-warn" disabled={move.isPending || !reason.trim()} onClick={() => move.mutate("stop")}>
            Unsubscribe
          </button>
        ) : null}
      </div>
    </Dialog>
  );
}

export function CampaignsTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [dating, setDating] = useState(false);
  const [opened, setOpened] = useState<Enrolment | null>(null);
  const enrolments = useQuery({
    queryKey: ["classic", "po", "enrolments", tenant.id, contact.id],
    retry: false,
    queryFn: () => fetchEnrolments(tenant.id, { contact_id: contact.id, limit: 100 }),
  });
  const cycles = useQuery({
    queryKey: ["classic", "po", "patient-cycles", tenant.id, contact.id, "history"],
    retry: false,
    queryFn: () => fetchCycles(tenant.id, { contact_id: contact.id, limit: 200 }),
  });
  const programs = useQuery({ queryKey: ["classic", "po", "programs", tenant.id], retry: false, queryFn: () => fetchPrograms(tenant.id, { include_inactive: true, limit: 200 }) });
  const programName = (id: string) => programs.data?.rows.find((item) => item.id === id)?.name ?? "";
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po"] });
  const canChange = access.canWrite("resupply.change") && contact.active;

  const columns: GridColumn<Enrolment>[] = [
    { id: "program", header: "Campaign", value: (row) => programName(row.program_id), cell: (row) => <button type="button" className="po-link" onClick={() => setOpened(row)}>{programName(row.program_id) || "Campaign"}</button> },
    { id: "status", header: "Status", value: (row) => ENROLMENT_STATUS[row.status] ?? row.status },
    { id: "started_on", header: "Start Date", value: (row) => row.started_on, cell: (row) => mdy(row.started_on) },
    { id: "next_due_on", header: "Next Order Date", value: (row) => row.next_due_on ?? "", cell: (row) => mdy(row.next_due_on) },
    { id: "items", header: "Products", value: (row) => row.items.map((item) => item.code).join(", ") },
    { id: "order", header: "Order #", value: (row) => row.order_id ?? "", cell: (row) => (row.order_id ? <Link to={orderPath(row.order_id)}>Open</Link> : "--") },
    { id: "status_reason", header: "Reason", hidden: true },
  ];
  const historyColumns: GridColumn<Cycle>[] = [
    { id: "due_on", header: "Due Date", value: (row) => row.due_on, cell: (row) => mdy(row.due_on) },
    { id: "status", header: "Status", value: (row) => CYCLE_STATUS[row.status] ?? row.status },
    { id: "items", header: "Products", value: (row) => row.items.map((item) => `${itemText(item)} x${item.confirmed_quantity ?? item.quantity}`).join(", ") },
    { id: "attempts", header: "Attempts", align: "right" },
    { id: "confirmed_at", header: "Confirmed On", value: (row) => row.confirmed_at ?? "", cell: (row) => mdy(row.confirmed_at) },
    { id: "order", header: "Order #", value: (row) => row.order_id ?? "", cell: (row) => (row.order_id ? <Link to={orderPath(row.order_id)}>Open</Link> : "--") },
    { id: "outcome_reason", header: "Reason" },
  ];

  return (
    <div>
      <section className="po-panel" aria-label="General Information">
        <div className="po-panel-head" style={{ display: "flex" }}>
          <span>General Information </span>
          <span style={{ flex: 1 }} />
          {canChange ? (
            <>
              <button type="button" className="cc-btn po-small" disabled={!enrolments.data?.rows.length} onClick={() => setDating(true)}>
                Update Next Order Date
              </button>
              <button type="button" className="cc-icon-button" aria-label="Add Campaign" title="Add Campaign" onClick={() => setAdding(true)}>
                <PlusCircle size={20} aria-hidden />
              </button>
            </>
          ) : null}
        </div>
        <div className="po-panel-body">
          <LoadState loading={enrolments.isPending} error={enrolments.error} onRetry={() => void enrolments.refetch()}>
            <DataGrid label="Campaigns" columns={columns} rows={enrolments.data?.rows ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
          </LoadState>
        </div>
      </section>
      <section className="po-panel" aria-label="Resupply Order History">
        <div className="po-panel-head">Resupply Order History</div>
        <div className="po-panel-body">
          <LoadState loading={cycles.isPending} error={cycles.error}>
            <DataGrid label="Resupply Order History" columns={historyColumns} rows={cycles.data?.rows ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
          </LoadState>
        </div>
      </section>
      {adding ? <AddCampaignDialog contact={contact} onClose={() => setAdding(false)} onSaved={refresh} /> : null}
      {dating && enrolments.data ? <NextOrderDateDialog enrolments={enrolments.data.rows} onClose={() => setDating(false)} onSaved={refresh} /> : null}
      {opened ? <SubscriptionDialog enrolment={opened} programName={programName(opened.program_id)} onClose={() => setOpened(null)} onSaved={refresh} /> : null}
    </div>
  );
}
