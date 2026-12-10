import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, DollarSign, History, MessageSquare } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchAccount } from "../../../../features/billing/api";
import type { Contact } from "../../../../features/contacts/api";
import { fetchPolicies } from "../../../../features/coverage/api";
import { fetchMessages, type Message } from "../../../../features/messaging/api";
import { DataGrid, LoadState, PatientHeaderCard, useClassicAccess, type GridColumn } from "../../../components";
import { firstLast, mdy, mdyTime, money, phone, words } from "../shared/format";
import { contactAddress, usePatientLists } from "./common";
import { CollectPaymentDialog } from "./tabs/PaymentReceiptsTab";

/**
 * The old patient info header: the patient's name, then DOB, CA ID, phones, email, gender,
 * primary insurance, balance due and address, with the alert line (DND Active, inactive) and
 * the icons on the right (timeline, patient chat, payment). The timeline opens the
 * communication log under the header.
 */

export function CommunicationLog({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const messages = useQuery({
    queryKey: ["classic", "po", "messages", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { contact_id: contactId, limit: 100 }),
  });
  const columns: GridColumn<Message>[] = [
    { id: "created_at", header: "Date", cell: (row) => mdyTime(row.sent_at ?? row.created_at) },
    { id: "channel", header: "Type", value: (row) => words(row.channel) },
    { id: "direction", header: "Direction", value: (row) => words(row.direction) },
    { id: "address", header: "To / From" },
    { id: "status", header: "Status", value: (row) => words(row.status) },
    { id: "body", header: "Message", value: (row) => (row.body.length > 120 ? `${row.body.slice(0, 120)}…` : row.body) },
  ];
  return (
    <section className="pt-section" aria-label="Communication Log">
      <div className="pt-section-head">Communication Log</div>
      <LoadState loading={messages.isPending} error={messages.error}>
        <DataGrid label="Communication Log" columns={columns} rows={messages.data?.rows ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
      </LoadState>
    </section>
  );
}

export function PatientHeader({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const lists = usePatientLists();
  const [timeline, setTimeline] = useState(false);
  const [paying, setPaying] = useState(false);
  const policies = useQuery({
    queryKey: ["classic", "po", "policies", tenant.id, contact.id],
    retry: false,
    queryFn: () => fetchPolicies(tenant.id, { contact_id: contact.id, inactive: true, limit: 100 }),
  });
  const account = useQuery({ queryKey: ["classic", "po", "account", tenant.id, contact.id], retry: false, queryFn: () => fetchAccount(tenant.id, contact.id) });
  const primary = policies.data?.rows.find((policy) => policy.active && policy.level === "P");
  const alerts = [contact.do_not_contact ? "DND Active" : "", contact.active ? "" : "Inactive patient"].filter(Boolean);
  return (
    <>
      <PatientHeaderCard
        name={firstLast(contact)}
        dateOfBirth={mdy(contact.dob)}
        homePhone={contact.phone ? phone(contact.phone) : ""}
        mobile={contact.mobile ? phone(contact.mobile) : ""}
        email={contact.email}
        alert={alerts.length ? alerts.join(", ") : undefined}
        extra={[
          { label: "Gender", value: lists.labelOf("gender", contact.gender) },
          { label: "Insurance(P)", value: primary ? primary.payer_name || primary.payer_id : "" },
          { label: "Balance Due", value: account.data ? money(account.data.balance_cents) : "" },
          { label: "Address", value: contactAddress(contact) },
          { label: "Last updated", value: mdy(contact.updated_at) },
        ]}
        actions={
          <span style={{ display: "inline-flex", gap: 4 }}>
            <button type="button" className="cc-icon-button" title="Timeline" aria-label="Timeline" aria-pressed={timeline} onClick={() => setTimeline(!timeline)}>
              <History size={18} aria-hidden />
            </button>
            <Link className="cc-icon-button" title="Patient Chat" aria-label="Patient Chat" to="/classic/chatDashboard">
              <MessageSquare size={18} aria-hidden />
            </Link>
            {access.canWrite("billing.payments.post") ? (
              <button type="button" className="cc-icon-button" title="Payment" aria-label="Payment" onClick={() => setPaying(true)}>
                <DollarSign size={18} aria-hidden />
              </button>
            ) : null}
          </span>
        }
      />
      {alerts.length ? (
        <div className="pt-alert-bar" role="status">
          <AlertTriangle size={16} aria-hidden /> {alerts.join(" · ")}
        </div>
      ) : null}
      {timeline ? <CommunicationLog contactId={contact.id} /> : null}
      {paying ? <CollectPaymentDialog contactId={contact.id} branchId={contact.branch_id} onClose={() => setPaying(false)} onSaved={() => undefined} /> : null}
    </>
  );
}
