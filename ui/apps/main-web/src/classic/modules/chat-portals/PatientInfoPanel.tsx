import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { inputOf, saveContact, type Contact } from "../../../features/contacts/api";
import { addAlert, changeAlert, fetchAlerts, type AlertKind } from "../../../features/contacts/recordApi";
import { fetchPolicies } from "../../../features/coverage/api";
import { downloadDocument, fetchDocuments, saveFile } from "../../../features/documents/api";
import { fetchOrders, STATUS_LABEL } from "../../../features/orders/api";
import { fetchAppointments } from "../../../features/scheduling/api";
import { messageOf } from "../../../lib/api";
import { Checkbox, Dialog, SelectField, TextArea, useClassicAccess, useClassicToast } from "../../components";
import { Avatar, contactName, dateText, dateTimeText, GENDER, listLabel, phoneText, useBranches, usePeople, useReferenceLists } from "./common";

/** The right pane of the old Patient Dashboard: who the patient is, their orders and documents. */
export function PatientInfoPanel({ contact, onClose }: { contact: Contact; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const name = contactName(contact);

  const policies = useQuery({
    queryKey: ["classic", "chat-policies", tenant.id, contact.id],
    retry: false,
    queryFn: () => fetchPolicies(tenant.id, { contact_id: contact.id, limit: 10 }).catch(() => ({ rows: [], total: 0 })),
  });
  const primary = policies.data?.rows.find((policy) => policy.level === "primary" && policy.in_force) ?? policies.data?.rows[0];

  const dnd = useMutation({
    mutationFn: (on: boolean) => saveContact(tenant.id, contact.id, { ...inputOf(contact), do_not_contact: on }),
    onSuccess: (saved) => {
      client.setQueryData(["classic", "contact", tenant.id, contact.id], saved);
      toast.success("Patient information saved successfully.");
    },
    onError: (error) => toast.error(messageOf(error)),
  });

  const address = [contact.city, [contact.state, contact.zip].filter(Boolean).join("- ")].filter(Boolean).join(", ");

  return (
    <aside className="cp-info" aria-label="Patient information">
      <div className="cp-info-card">
        <Avatar name={name} size={44} dnd={contact.do_not_contact} />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 4 }}>
            <Link className="cp-info-name" to={`/classic/dashboard/user/patientManagement/${contact.id}`}>
              {name}
            </Link>
            <button type="button" className="cp-icon-btn" aria-label="Close patient information" onClick={onClose}>
              <X size={16} aria-hidden />
            </button>
          </div>
          <dl className="cp-facts">
            <dt>DOB:</dt>
            <dd>{dateText(contact.dob) || "-"}</dd>
            <dt>Gender:</dt>
            <dd>{GENDER[contact.gender] ?? (contact.gender || "-")}</dd>
            <dt title="Preferred Contact Method">PCM:</dt>
            <dd>{contact.contact_methods.join(", ") || "-"}</dd>
            <dt>Mobile:</dt>
            <dd>{phoneText(contact.mobile) || "-"}</dd>
            <dt>Email:</dt>
            <dd title={contact.email}>{contact.email || "-"}</dd>
            <dt>Address:</dt>
            <dd title={address}>{address || "-"}</dd>
            <dt>Insurance:</dt>
            <dd title={primary?.payer_name}>{primary?.payer_name || "-"}</dd>
          </dl>
        </div>
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "flex-end", margin: "8px 0" }}>
        <Checkbox
          label="Activate DND"
          checked={contact.do_not_contact}
          disabled={!access.canWrite("contacts.change") || dnd.isPending}
          onChange={(event) => dnd.mutate(event.target.checked)}
        />
        <AlertsField contactId={contact.id} canChange={access.canWrite("contacts.change")} />
      </div>
      <PatientOrders contactId={contact.id} />
      <PatientDocuments contactId={contact.id} />
    </aside>
  );
}

export const ALERT_KINDS: { value: AlertKind; label: string }[] = [
  { value: "vip", label: "VIP" },
  { value: "insurance", label: "Insurance" },
  { value: "other", label: "Other" },
];

/** "Set Alerts": the patient's alerts, the ones on shown first. Picking a kind adds one or
 *  turns one off. */
function AlertsField({ contactId, canChange }: { contactId: string; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const [adding, setAdding] = useState<AlertKind | "">("");
  const [text, setText] = useState("");
  const key = ["classic", "chat-alerts", tenant.id, contactId];
  const alerts = useQuery({ queryKey: key, retry: false, queryFn: () => fetchAlerts(tenant.id, contactId) });
  const active = (alerts.data ?? []).filter((alert) => alert.active);
  const done = () => void client.invalidateQueries({ queryKey: key });
  const add = useMutation({
    mutationFn: () => addAlert(tenant.id, contactId, { kind: adding || "other", text: text.trim(), active: true }),
    onSuccess: () => {
      toast.success("Alert added.");
      setAdding("");
      setText("");
      done();
    },
    onError: (error) => toast.error(messageOf(error)),
  });
  const off = useMutation({
    mutationFn: (alertId: string) => {
      const alert = active.find((item) => item.id === alertId);
      return changeAlert(tenant.id, contactId, alertId, { kind: alert?.kind ?? "other", text: alert?.text ?? "", active: false });
    },
    onSuccess: () => {
      toast.success("Alert turned off.");
      done();
    },
    onError: (error) => toast.error(messageOf(error)),
  });
  return (
    <div style={{ flex: 1, minWidth: 0 }}>
      <SelectField
        label="Set Alerts"
        placeholder="Select"
        disabled={!canChange}
        options={ALERT_KINDS}
        value=""
        onChange={(event) => setAdding(event.target.value as AlertKind)}
      />
      {active.length ? (
        <ul className="cp-doc-list" aria-label="Alerts">
          {active.map((alert) => (
            <li key={alert.id}>
              <span className="cp-waiting" title={alert.text}>
                {alert.label}
                {alert.text ? `: ${alert.text}` : ""}
              </span>
              {canChange ? (
                <button type="button" className="cp-icon-btn" aria-label={`Turn off ${alert.label}`} disabled={off.isPending} onClick={() => off.mutate(alert.id)}>
                  <X size={12} aria-hidden />
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {adding ? (
        <Dialog
          title={`Add ${ALERT_KINDS.find((kind) => kind.value === adding)?.label ?? ""} alert`}
          onClose={() => setAdding("")}
          actions={
            <>
              <button type="button" className="cc-btn cc-btn-accent" disabled={add.isPending} onClick={() => add.mutate()}>
                Save
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAdding("")}>
                Cancel
              </button>
            </>
          }
        >
          <TextArea label="Alert text" rows={3} maxLength={500} value={text} onChange={(event) => setText(event.target.value)} />
        </Dialog>
      ) : null}
    </div>
  );
}

function PatientOrders({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const lists = useReferenceLists();
  const branches = useBranches();
  const people = usePeople();
  const [all, setAll] = useState(true);
  const [index, setIndex] = useState(0);
  const orders = useQuery({
    queryKey: ["classic", "chat-orders", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contactId, status: "open", limit: 50 }),
  });
  const appointments = useQuery({
    queryKey: ["classic", "chat-appointments", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchAppointments(tenant.id, { contact_id: contactId, limit: 50 }).catch(() => ({ rows: [], total: 0 })),
  });
  const open = orders.data?.rows ?? [];
  const order = open[Math.min(index, Math.max(open.length - 1, 0))];
  const upcoming = (appointments.data?.rows ?? []).filter((item) => item.status !== "cancelled").sort((a, b) => a.starts_at.localeCompare(b.starts_at));
  const appointmentOf = (orderId: string) => upcoming.find((item) => item.order_id === orderId);
  const loading = orders.isPending || appointments.isPending;

  return (
    <section aria-label="Orders">
      <div className="cp-section-head">
        <span>Orders</span>
        <Checkbox label="All" checked={all} onChange={(event) => setAll(event.target.checked)} />
      </div>
      {loading ? <p className="cc-loading">Loading…</p> : null}
      {orders.error ? <p role="alert">{messageOf(orders.error)}</p> : null}
      {!loading && all ? (
        <>
          <div className="cp-section-head" style={{ marginTop: 0 }}>
            <span>Appointments</span>
          </div>
          {upcoming.length ? (
            upcoming.map((item) => (
              <div key={item.id} className="cp-appointment">
                <CalendarDays size={16} aria-hidden style={{ color: "var(--cc-icon)" }} />
                <strong style={{ flex: 1 }}>{dateText(item.local_starts || item.starts_at)}</strong>
                <span style={{ fontSize: 12 }}>{dateTimeText(item.starts_at).split(" ").slice(1).join(" ")}</span>
              </div>
            ))
          ) : (
            <p className="cc-loading">No data found to display.</p>
          )}
        </>
      ) : null}
      {!loading && !all ? (
        open.length && order ? (
          <>
            <div className="cp-order-tabs" role="tablist" aria-label="Open orders">
              {open.map((item, position) => (
                <button key={item.id} type="button" role="tab" aria-selected={item.id === order.id} onClick={() => setIndex(position)}>
                  {item.number}
                </button>
              ))}
            </div>
            <dl className="cp-folder">
              <dt>Order Type:</dt>
              <dd>
                <Link to={`/classic/dashboard/user/orders/${order.id}`}>{listLabel(lists, "order_type", order.order_type, "orders") || "-"}</Link>
              </dd>
              <dt>Workflow Status:</dt>
              <dd>{STATUS_LABEL[order.status] ?? order.status}</dd>
              <dt>Order Owner:</dt>
              <dd>{people.find((person) => person.user_id === order.owner_id)?.full_name || (order.owner_id ? "Assigned" : "-")}</dd>
              <dt>Assign To:</dt>
              <dd>{people.find((person) => person.user_id === order.assignee_id)?.full_name || (order.assignee_id ? "Assigned" : "-")}</dd>
              <dt>Date Needed:</dt>
              <dd>{dateText(order.needed_date) || "-"}</dd>
              <dt>Order Branch:</dt>
              <dd>{branches.find((branch) => branch.id === order.branch_id)?.name || "-"}</dd>
              <dt>Appoint. Date &amp; Time:</dt>
              <dd>{dateTimeText(appointmentOf(order.id)?.starts_at) || "-"}</dd>
            </dl>
          </>
        ) : (
          <p className="cc-loading">No data found to display.</p>
        )
      ) : null}
    </section>
  );
}

function PatientDocuments({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useReferenceLists();
  const documents = useQuery({
    queryKey: ["classic", "chat-documents", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchDocuments(tenant.id, { owner_type: "contact", owner_id: contactId, limit: 50 }),
  });
  const open = async (id: string) => {
    try {
      saveFile(await downloadDocument(tenant.id, id));
    } catch (error) {
      toast.error(messageOf(error));
    }
  };
  return (
    <section aria-label="Documents">
      <div className="cp-section-head">
        <span>Documents</span>
      </div>
      {documents.isPending ? <p className="cc-loading">Loading…</p> : null}
      {documents.error ? <p role="alert">{messageOf(documents.error)}</p> : null}
      {!documents.isPending && !documents.data?.rows.length ? <p className="cc-loading">No data found to display.</p> : null}
      <ul className="cp-doc-list">
        {(documents.data?.rows ?? []).map((document) => (
          <li key={document.id}>
            <button type="button" className="cc-link" style={{ border: 0, background: "none", padding: 0, color: "var(--cc-blue)", cursor: "pointer", textAlign: "left" }} onClick={() => void open(document.id)}>
              {document.title || listLabel(lists, "document_type", document.kind, "documents")}
            </button>
            <span>{dateText(document.received_at)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
