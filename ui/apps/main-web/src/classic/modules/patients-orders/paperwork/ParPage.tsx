import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  AUTH_STATUS,
  decideAuthorization,
  KIND,
  linkAuthorizationOrder,
  renewAuthorization,
  saveAuthLines,
  saveAuthorization,
  type AuthDecision,
  type AuthLine,
} from "../../../../features/coverage/api";
import { fetchDocuments } from "../../../../features/documents/api";
import { fetchMedical, fetchOrder, fetchOrders, STATUS_LABEL } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import { orderPath, patientPath } from "../buckets/orderGrid";
import { firstLast, mdy, phone, words } from "../shared/format";
import { useBranches, useContacts, usePeople } from "../shared/lookups";
import { RecordNotes } from "../shared/RecordNotes";
import { doctorName, useDoctors } from "./doctors";
import { ParAuditGrid, ParLogGrid, useAuthorization } from "./parParts";
import "../buckets/buckets.css";

/**
 * The old PAR page (Add Auth Information): the insurance and PAR number, type, status,
 * dates and units, who works it, the services and who authorized it; the provider
 * information (ordering branch, physician and facility from the directory's doctor with the
 * order's NPI); the diagnosis codes of the order's medical part; "Order Prior Authorization
 * Details" (the products and units approved, used and left); then Notes, Documents,
 * Associated PAR (with joining more of the patient's orders), and the actions (Save, change
 * status, Renew), with the PAR Audit and Communication log.
 */

interface LineDraft {
  hcpcs: string;
  units: string;
}

const DECISIONS = Object.entries(AUTH_STATUS)
  .filter(([value]) => value !== "drafted")
  .map(([value, label]) => ({ value, label }));

function StatusDialog({ authorizationId, onClose, onDone }: { authorizationId: string; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [status, setStatus] = useState("");
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [decided, setDecided] = useState("");
  const [error, setError] = useState("");
  const save = useMutation({
    mutationFn: () =>
      decideAuthorization(tenant.id, authorizationId, {
        status: status as AuthDecision["status"],
        note,
        ...(reason ? { reason } : {}),
        ...(decided ? { decided_on: decided } : {}),
      }),
    onSuccess: () => {
      toast.success("PAR status saved successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Change PAR Status"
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
              if (!status) return setError("Status is required.");
              save.mutate();
            }}
          >
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Status" required placeholder="Select" error={error} options={DECISIONS} value={status} onChange={(event) => setStatus(event.target.value)} />
        <DateField label="Decided On" value={decided} onChange={(event) => setDecided(event.target.value)} />
        {status === "denied" ? <TextField label="Denial Reason" value={reason} onChange={(event) => setReason(event.target.value)} /> : null}
      </FormGrid>
      <TextArea label="Comments" rows={3} value={note} onChange={(event) => setNote(event.target.value)} />
    </Dialog>
  );
}

export function ParPage() {
  const { authorizationId = "" } = useParams();
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const branches = useBranches();
  const par = useAuthorization(authorizationId);
  const auth = par.data?.authorization;
  const order = useQuery({
    queryKey: ["classic", "po", "order", tenant.id, auth?.order_id],
    enabled: Boolean(auth?.order_id),
    retry: false,
    queryFn: () => fetchOrder(tenant.id, auth!.order_id),
  });
  const contacts = useContacts([order.data?.contact_id]);
  const contact = order.data ? contacts.get(order.data.contact_id) : undefined;
  const docs = useQuery({
    queryKey: ["classic", "po", "docs", tenant.id, "order", auth?.order_id],
    enabled: Boolean(auth?.order_id),
    retry: false,
    queryFn: () => fetchDocuments(tenant.id, { owner_type: "order", owner_id: auth!.order_id, limit: 50 }),
  });

  const [number, setNumber] = useState("");
  const [reference, setReference] = useState("");
  const [starts, setStarts] = useState("");
  const [ends, setEnds] = useState("");
  const [units, setUnits] = useState("");
  const [assignee, setAssignee] = useState("");
  const [services, setServices] = useState("");
  const [authorizedBy, setAuthorizedBy] = useState("");
  const [comments, setComments] = useState("");
  const [joinOrder, setJoinOrder] = useState("");
  const people = usePeople();
  const doctors = useDoctors([order.data?.prescriber_npi]);
  const doctor = order.data ? doctors.get(order.data.prescriber_npi) : undefined;
  const medical = useQuery({
    queryKey: ["classic", "po", "medical", tenant.id, auth?.order_id],
    enabled: Boolean(auth?.order_id),
    retry: false,
    queryFn: () => fetchMedical(tenant.id, auth!.order_id),
  });
  const icdCodes = [...new Set((medical.data?.lines ?? []).flatMap((line) => line.diagnoses))];
  const patientOrders = useQuery({
    queryKey: ["classic", "po", "patient-orders", tenant.id, order.data?.contact_id],
    enabled: Boolean(order.data?.contact_id),
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: order.data!.contact_id, limit: 200 }),
  });
  const joined = new Set([auth?.order_id, ...(par.data?.orders ?? []).map((link) => link.order_id)]);
  const joinable = (patientOrders.data?.rows ?? []).filter((entry) => !joined.has(entry.id));
  const numberOf = (id: string) => patientOrders.data?.rows.find((entry) => entry.id === id)?.number ?? id.slice(0, 8);
  const [lines, setLines] = useState<LineDraft[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [changing, setChanging] = useState(false);
  useEffect(() => {
    if (!par.data) return;
    const found = par.data.authorization;
    setNumber(found.number);
    setReference(found.reference);
    setStarts(found.starts);
    setEnds(found.ends);
    setUnits(found.units === null ? "" : String(found.units));
    setAssignee(found.assignee_id ?? "");
    setServices(found.services ?? "");
    setAuthorizedBy(found.authorized_by ?? "");
    setComments(par.data.comments ?? "");
    setLines(par.data.lines.map((line) => ({ hcpcs: line.hcpcs, units: line.units_approved === null ? "" : String(line.units_approved) })));
  }, [par.data]);

  const canChange = access.canWrite("coverage.records.change");
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po", "par"] });
  const save = useMutation({
    mutationFn: async () => {
      await saveAuthorization(tenant.id, authorizationId, {
        number,
        reference,
        starts,
        ends,
        units: units === "" ? null : Number(units),
        assignee_id: assignee || null,
        services,
        authorized_by: authorizedBy,
        comments,
      });
      const body: AuthLine[] = lines
        .filter((line) => line.hcpcs.trim())
        .map((line) => ({ hcpcs: line.hcpcs.trim().toUpperCase(), units_approved: line.units === "" ? null : Number(line.units) }));
      await saveAuthLines(tenant.id, authorizationId, body);
    },
    onSuccess: () => {
      toast.success("PAR saved successfully.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const renew = useMutation({
    mutationFn: () => renewAuthorization(tenant.id, authorizationId),
    onSuccess: (found) => {
      toast.success("PAR renewed successfully.");
      void navigate(`/classic/dashboard/user/pars/${found.authorization.id}`);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const join = useMutation({
    mutationFn: () => linkAuthorizationOrder(tenant.id, authorizationId, joinOrder),
    onSuccess: () => {
      toast.success("PAR joined to the order successfully.");
      setJoinOrder("");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const submit = () => {
    const found: Record<string, string> = {};
    if (!number.trim()) found.number = "PAR No. is Required";
    if (units !== "" && !/^\d+$/.test(units)) found.units = "Only numbers allowed";
    setErrors(found);
    if (Object.keys(found).length === 0) save.mutate();
  };

  const title = auth ? `PAR ${auth.number || ""}`.trim() : "PAR";
  const header = useMemo(() => ({ title }), [title]);
  useClassicHeader(header);

  const lineColumns: GridColumn<{ hcpcs: string; units_approved: number | null; units_used: number; units_remaining: number | null; carried: boolean }>[] = [
    { id: "hcpcs", header: "HCPCS" },
    { id: "units_approved", header: "Units Approved", align: "right", value: (row) => row.units_approved ?? "" },
    { id: "units_used", header: "Units Used", align: "right" },
    { id: "units_remaining", header: "Units Remaining", align: "right", value: (row) => row.units_remaining ?? "" },
    { id: "carried", header: "Carried From Renewal", value: (row) => (row.carried ? "Yes" : "No") },
  ];

  return (
    <LoadState loading={par.isPending} error={par.error} onRetry={() => void par.refetch()}>
      {auth && par.data ? (
        <div>
          {par.data.warnings.length ? (
            <div className="cc-alert" data-tone="warning" role="status">
              {par.data.warnings.map((warning) => warning.text).join(" ")}
            </div>
          ) : null}
          <Card title="Add Auth Information">
            <FormGrid>
              <TextField label="Insurance" readOnly value={auth.payer_name} />
              <SelectField label="Assign To" placeholder="Select" options={people.options} value={assignee} disabled={!canChange} onChange={(event) => setAssignee(event.target.value)} />
              <TextField label="PAR No" required maxLength={25} value={number} error={errors.number} disabled={!canChange} onChange={(event) => setNumber(event.target.value)} />
              <TextField label="Reference #" value={reference} disabled={!canChange} onChange={(event) => setReference(event.target.value)} />
              <TextField label="Type" readOnly value={KIND[auth.kind] ?? words(auth.kind)} />
              <TextField label="Status" readOnly value={AUTH_STATUS[auth.status] ?? auth.status} />
              <TextField label="Services" maxLength={200} value={services} disabled={!canChange} onChange={(event) => setServices(event.target.value)} />
              <DateField label="Start Date" value={starts} disabled={!canChange} onChange={(event) => setStarts(event.target.value)} />
              <DateField label="End Date" value={ends} disabled={!canChange} onChange={(event) => setEnds(event.target.value)} />
              <TextField label="No. Of Units" value={units} error={errors.units} disabled={!canChange} onChange={(event) => setUnits(event.target.value)} />
              <TextField label="Authorized by" maxLength={120} value={authorizedBy} disabled={!canChange} onChange={(event) => setAuthorizedBy(event.target.value)} />
              <TextField label="Channel" readOnly value={words(auth.channel)} />
              <TextField label="Submitted On" readOnly value={mdy(auth.submitted_at)} />
              <TextField label="Decided On" readOnly value={mdy(auth.decided_on)} />
              <TextField label="Appeal By" readOnly value={mdy(auth.appeal_by)} />
            </FormGrid>
            {par.data.denial_reason ? <p className="cc-field-error">Denial reason: {par.data.denial_reason}</p> : null}
            {par.data.asked_for ? <p className="cc-field-hint">Payer asked for: {par.data.asked_for}</p> : null}
            <TextArea label="Comments" maxLength={2000} value={comments} disabled={!canChange} onChange={(event) => setComments(event.target.value)} />
          </Card>

          <Card title="Provider Information">
            <div className="pb-detail">
              <div>
                <h4 className="po-section-title">Ordering Branch Details</h4>
                <dl className="pb-kv">
                  <dt>Branch:</dt>
                  <dd>{branches.nameOf(order.data?.branch_id) || "--"}</dd>
                  <dt>NPI:</dt>
                  <dd>{branches.list.find((branch) => branch.id === order.data?.branch_id)?.npi || "--"}</dd>
                  <dt>Phone:</dt>
                  <dd>{branches.list.find((branch) => branch.id === order.data?.branch_id)?.phone || "--"}</dd>
                </dl>
              </div>
              <div>
                <h4 className="po-section-title">Ordering Physicain Details</h4>
                <dl className="pb-kv">
                  <dt>Doctor:</dt>
                  <dd>{doctorName(doctor?.person) || order.data?.prescriber_name || "--"}</dd>
                  <dt>NPI:</dt>
                  <dd>{order.data?.prescriber_npi || "--"}</dd>
                  <dt>Phone / Fax:</dt>
                  <dd>{doctor ? `${phone(doctor.person.phone) || "--"} / ${phone(doctor.person.fax) || "--"}` : "--"}</dd>
                </dl>
              </div>
              <div>
                <h4 className="po-section-title">Facility Details</h4>
                <dl className="pb-kv">
                  <dt>Facility:</dt>
                  <dd>{doctor?.place?.name || "--"}</dd>
                  <dt>NPI:</dt>
                  <dd>{doctor?.place?.npi || "--"}</dd>
                  <dt>Phone / Fax:</dt>
                  <dd>{doctor?.place ? `${phone(doctor.place.phone) || "--"} / ${phone(doctor.place.fax) || "--"}` : "--"}</dd>
                </dl>
              </div>
              <div>
                <h4 className="po-section-title">Diagnosis ICD-10 codes</h4>
                <p>{icdCodes.length ? icdCodes.join(", ") : medical.error ? messageOf(medical.error) : "--"}</p>
              </div>
            </div>
          </Card>

          <Card title="Order Prior Authorization Details">
            {canChange ? (
              <div>
                {lines.map((line, index) => (
                  <div key={index} className="po-toolbar">
                    <TextField
                      label="HCPCS"
                      value={line.hcpcs}
                      onChange={(event) => setLines(lines.map((entry, at) => (at === index ? { ...entry, hcpcs: event.target.value } : entry)))}
                    />
                    <TextField
                      label="Units Approved"
                      value={line.units}
                      onChange={(event) => setLines(lines.map((entry, at) => (at === index ? { ...entry, units: event.target.value } : entry)))}
                    />
                    <button type="button" className="cc-icon-button" aria-label={`Remove line ${index + 1}`} onClick={() => setLines(lines.filter((_entry, at) => at !== index))}>
                      <Trash2 size={16} aria-hidden />
                    </button>
                  </div>
                ))}
                <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setLines([...lines, { hcpcs: "", units: "" }])}>
                  <Plus size={14} aria-hidden /> Add Product
                </button>
              </div>
            ) : null}
            <DataGrid label="PAR products" columns={lineColumns} rows={par.data.lines} rowKey={(row) => row.hcpcs} defaultPageSize={10} />
          </Card>

          <Tabs
            label="PAR"
            items={[
              {
                id: "notes",
                label: "Notes",
                content: <RecordNotes records={[{ type: "authorization", id: auth.id, tag: "PAR Note" }]} />,
              },
              {
                id: "documents",
                label: "Documents",
                content: (
                  <LoadState loading={docs.isPending} error={docs.error}>
                    <ul>
                      {(docs.data?.rows ?? []).map((doc) => (
                        <li key={doc.id}>
                          <Link to={`/classic/document/documentManagement/${doc.id}`}>{doc.title || words(doc.kind)}</Link> · {mdy(doc.received_at)}
                        </li>
                      ))}
                    </ul>
                    {docs.data?.rows.length ? null : <p className="cc-loading">No documents on the order.</p>}
                  </LoadState>
                ),
              },
              {
                id: "associated",
                label: "Associated PAR",
                content: (
                  <div>
                    <dl className="pb-kv">
                      <dt>Order No</dt>
                      <dd>{order.data ? <Link to={orderPath(order.data.id)}>{order.data.number}</Link> : "--"}</dd>
                      <dt>Order Type Dsc.</dt>
                      <dd>{words(order.data?.order_type)}</dd>
                      <dt>Workflow Dsc.</dt>
                      <dd>{order.data ? (STATUS_LABEL[order.data.status] ?? order.data.status) : "--"}</dd>
                      <dt>Patient</dt>
                      <dd>{contact ? <Link to={patientPath(contact.id)}>{firstLast(contact)}</Link> : "--"}</dd>
                      <dt>Linked PAR</dt>
                      <dd>{auth.linked_to ? <Link to={`/classic/dashboard/user/pars/${auth.linked_to}`}>Open</Link> : "--"}</dd>
                    </dl>
                    <h4 className="po-section-title">Joined Orders</h4>
                    {par.data.orders?.length ? (
                      <ul>
                        {par.data.orders.map((link) => (
                          <li key={link.order_id}>
                            <Link to={orderPath(link.order_id)}>{numberOf(link.order_id)}</Link> · {words(link.how)} {mdy(link.linked_at)}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="cc-loading">This PAR covers only its own order.</p>
                    )}
                    {canChange ? (
                      <div className="po-toolbar">
                        <SelectField
                          label="Join Order"
                          placeholder="Select"
                          options={joinable.map((entry) => ({ value: entry.id, label: `${entry.number} - ${words(entry.order_type)}` }))}
                          value={joinOrder}
                          onChange={(event) => setJoinOrder(event.target.value)}
                        />
                        <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={!joinOrder || join.isPending} onClick={() => join.mutate()}>
                          Join
                        </button>
                      </div>
                    ) : null}
                  </div>
                ),
              },
              { id: "audit", label: "PAR Audit", content: <ParAuditGrid authorizationId={auth.id} /> },
              { id: "communication", label: "Communication", content: <ParLogGrid authorizationId={auth.id} /> },
            ]}
          />
          {canChange ? (
            <Card title="Actions">
              <div className="po-actions" style={{ justifyContent: "flex-start" }}>
                <button type="button" className="cc-btn" disabled={save.isPending} onClick={submit}>
                  Save
                </button>
                <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setChanging(true)}>
                  Change Status
                </button>
                <button type="button" className="cc-btn cc-btn-stroked" disabled={renew.isPending} onClick={() => renew.mutate()}>
                  Renew
                </button>
              </div>
            </Card>
          ) : null}
          {changing ? <StatusDialog authorizationId={auth.id} onClose={() => setChanging(false)} onDone={refresh} /> : null}
        </div>
      ) : null}
    </LoadState>
  );
}
