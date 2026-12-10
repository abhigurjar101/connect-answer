import { useQuery } from "@tanstack/react-query";
import { ArrowDownUp, FileText, MessageSquare } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchDocuments } from "../../../../features/documents/api";
import { STATUS_LABEL, type Order, type OrderSearch } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, LoadState, PatientHeaderCard, Tabs, type GridColumn } from "../../../components";
import { firstLast, lastFirst, mdy, money, phone, words } from "../shared/format";
import { useBranches, useContacts, usePeople } from "../shared/lookups";
import { RecordNotes } from "../shared/RecordNotes";
import { daysOutstanding, DaysCell, orderPath, ownerOf, patientPath, useOrders } from "./orderGrid";
import { OrderAppointment, PatientMessages, PatientTeamChat } from "./PatientTabs";
import "./buckets.css";

/**
 * The old patient dashboard view of a bucket (dashboard-grid-list): on the left the
 * bucket's orders as a list (initial, "Patient (Order #)", order type, days outstanding)
 * with a search and "Sort By"; in the middle the chosen patient's header and the Summary,
 * Order, Notes, My Team (the patient's own team channel) and External (messages with the
 * patient) tabs; on the right the info panel with the patient's documents.
 */

type Item = Order["items"][number];

const ITEM_COLUMNS: GridColumn<Item>[] = [
  { id: "code", header: "Product ID" },
  { id: "quantity", header: "Qty", align: "right" },
  { id: "price_type", header: "Price Type", value: (item) => words(item.price_type) },
  { id: "modifiers", header: "Modifiers", value: (item) => item.modifiers.join(", ") },
  { id: "charge_cents", header: "Charge($)", align: "right", value: (item) => money(item.charge_cents) },
  { id: "authorization_required", header: "PAR Required", value: (item) => (item.authorization_required ? "Yes" : "No") },
];

function Summary({ order }: { order: Order }) {
  const people = usePeople();
  const branches = useBranches();
  const facts: [string, ReactNode][] = [
    ["Order # / Order Legacy ID", `${order.number}${order.external_id ? ` / ${order.external_id}` : ""}`],
    ["Type", words(order.order_type)],
    ["Created On", mdy(order.created_at)],
    ["Workflow Status", STATUS_LABEL[order.status] ?? order.status],
    ["Billing/Setup Date", mdy(order.order_date) || "--"],
    ["Order Owner / Assign To", `${people.nameOf(ownerOf(order)) || "--"} / ${people.nameOf(order.assignee_id) || "--"}`],
    ["Date Needed", mdy(order.needed_date) || "--"],
    ["Branch Office", branches.nameOf(order.branch_id) || "--"],
    ["Ordering Doctor", order.prescriber_name || "--"],
    ["Appointment", <OrderAppointment key="appt" orderId={order.id} />],
  ];
  return (
    <div className="pb-summary" aria-label="Order summary">
      {facts.map(([label, value]) => (
        <div key={label}>
          <b>{label}</b>
          <span>{value}</span>
        </div>
      ))}
    </div>
  );
}

function DocumentsPanel({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const docs = useQuery({
    queryKey: ["classic", "po", "docs", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchDocuments(tenant.id, { owner_type: "contact", owner_id: contactId, limit: 50 }),
  });
  return (
    <aside className="cc-card" aria-label="Info panel">
      <div className="cc-card-head">
        <FileText size={16} aria-hidden /> <span>Documents</span>
      </div>
      <div className="cc-card-body">
        <LoadState loading={docs.isPending} error={docs.error}>
          {docs.data?.rows.length ? (
            <ul className="pb-list-items">
              {docs.data.rows.map((doc) => (
                <li key={doc.id} style={{ padding: "4px 0", borderBottom: "1px solid var(--cc-border)" }}>
                  <Link to={`/classic/document/documentManagement/${doc.id}`}>{doc.title || words(doc.kind)}</Link>
                  <div className="pb-item-sub">
                    {words(doc.kind)} · {mdy(doc.received_at)}
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="cc-loading">No documents.</p>
          )}
        </LoadState>
      </div>
    </aside>
  );
}

export function PatientDashboard({ label, search, queryKey }: { label: string; search: OrderSearch; queryKey: string }) {
  const orders = useOrders(queryKey, search);
  const contacts = useContacts((orders.data?.rows ?? []).map((order) => order.contact_id));
  const branches = useBranches();
  const [text, setText] = useState("");
  const [desc, setDesc] = useState(true);
  const [chosen, setChosen] = useState<string | null>(null);
  const list = useMemo(() => {
    const needle = text.trim().toLowerCase();
    return (orders.data?.rows ?? [])
      .map((order) => ({ order, contact: contacts.get(order.contact_id), days: daysOutstanding(order) }))
      .filter(({ order, contact }) => !needle || `${lastFirst(contact)} ${order.number} ${order.order_type}`.toLowerCase().includes(needle))
      .sort((a, b) => (desc ? b.days - a.days : a.days - b.days));
  }, [orders.data, contacts, text, desc]);
  const current = list.find((entry) => entry.order.id === chosen);
  return (
    <div className="pb-panels">
      <section className="pb-list" aria-label={`${label} list`}>
        <div className="pb-list-head">
          <span className="pb-list-title">
            {label} ({list.length})
          </span>
          <div style={{ display: "flex", gap: 6 }}>
            <input type="search" placeholder="Search" aria-label="Search" value={text} onChange={(event) => setText(event.target.value)} style={{ flex: 1 }} />
            <button type="button" className="cc-btn cc-btn-stroked po-small" title="Sort By Day Outstanding" onClick={() => setDesc(!desc)}>
              <ArrowDownUp size={14} aria-hidden /> Day Outstanding
            </button>
          </div>
        </div>
        <LoadState loading={orders.isPending} error={orders.error} onRetry={() => void orders.refetch()}>
          <ul className="pb-list-items">
            {list.map(({ order, contact, days }) => (
              <li key={order.id}>
                <button type="button" className="pb-item" aria-current={order.id === chosen} onClick={() => setChosen(order.id)}>
                  <span className="pb-avatar" aria-hidden>
                    {(contact?.first_name ?? "?").slice(0, 1).toUpperCase()}
                  </span>
                  <span className="pb-item-text">
                    <span className="pb-item-title">
                      {firstLast(contact) || "Patient"} ({order.number})
                    </span>
                    <span className="pb-item-sub">{words(order.order_type)}</span>
                  </span>
                  <span title="Days Outstanding">
                    <DaysCell days={days} />
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </LoadState>
      </section>
      <section aria-label="Patient">
        {current ? (
          <>
            <PatientHeaderCard
              name={firstLast(current.contact) || "Patient"}
              dateOfBirth={mdy(current.contact?.dob)}
              caId={current.contact?.label || undefined}
              homePhone={phone(current.contact?.phone)}
              mobile={phone(current.contact?.mobile)}
              email={current.contact?.email}
              branch={branches.nameOf(current.order.branch_id)}
              extra={[{ label: "Ordering Doctor", value: current.order.prescriber_name }]}
              actions={
                <span style={{ display: "inline-flex", gap: 6 }}>
                  <Link className="cc-btn cc-btn-stroked po-small" to={patientPath(current.order.contact_id)}>
                    Patient
                  </Link>
                  <Link className="cc-btn po-small" to={orderPath(current.order.id)}>
                    Order
                  </Link>
                </span>
              }
            />
            <Tabs
              label="Patient dashboard"
              items={[
                { id: "summary", label: "Summary", content: <Summary order={current.order} /> },
                {
                  id: "orders",
                  label: "Order",
                  content: (
                    <DataGrid label="Order products" columns={ITEM_COLUMNS} rows={current.order.items} rowKey={(item) => item.id} defaultPageSize={10} />
                  ),
                },
                {
                  id: "internalNotes",
                  label: "Notes",
                  content: (
                    <RecordNotes
                      records={[
                        { type: "order", id: current.order.id, tag: "Order Note" },
                        { type: "contact", id: current.order.contact_id, tag: "Patient Note" },
                      ]}
                    />
                  ),
                },
                {
                  id: "myTeam",
                  label: "My Team",
                  content: <PatientTeamChat contactId={current.order.contact_id} />,
                },
                { id: "external", label: "External", content: <PatientMessages contactId={current.order.contact_id} /> },
              ]}
            />
          </>
        ) : (
          <div className="pb-empty">
            <MessageSquare size={96} strokeWidth={1} aria-hidden />
            <p>Select a patient or order to see its information.</p>
            {orders.error ? <p>{messageOf(orders.error)}</p> : null}
          </div>
        )}
      </section>
      {current ? <DocumentsPanel contactId={current.order.contact_id} /> : <span />}
    </div>
  );
}
