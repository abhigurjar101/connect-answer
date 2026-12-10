import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, RotateCcw, User } from "lucide-react";
import { useMemo } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  canRetryIn,
  canRetryOut,
  fetchConnections,
  fetchInbound,
  fetchOutbound,
  IN_STATUS,
  OUT_STATUS,
  retryInbound,
  retryOutbound,
} from "../../../../features/integrations/api";
import { STATUS_LABEL } from "../../../../features/orders/api";
import { fetchProMembers, fetchSignatures } from "../../../../features/portal/proApi";
import { messageOf } from "../../../../lib/api";
import { DataGrid, StatusChip, useClassicAccess, useClassicToast, type GridColumn } from "../../../components";
import { lastFirst, mdyTime, words } from "../shared/format";
import { useContacts } from "../shared/lookups";
import { orderPath, patientPath, useOrdersById } from "./orderGrid";

/**
 * The old "Sync History" and "SEP Stream" buckets.
 *
 * Sync History is what went to and came from the organization's connected systems (the
 * integration log): each message with its connection, status, when, the problem if any,
 * and the patient and order it touched; a failed one can be sent or retried again.
 *
 * SEP Stream is the paperwork sent to doctors to sign electronically on the doctors'
 * portal: who received it and when, and when it was signed, declined or withdrawn.
 */

function OpenButtons({ orderId, contactId }: { orderId: string; contactId: string }) {
  const navigate = useNavigate();
  return (
    <span className="po-row-actions" onClick={(event) => event.stopPropagation()}>
      {orderId ? (
        <button type="button" className="cc-icon-button" title="Order" aria-label="Open order" onClick={() => void navigate(orderPath(orderId))}>
          <FileText size={16} aria-hidden />
        </button>
      ) : null}
      {contactId ? (
        <button type="button" className="cc-icon-button" title="Patient" aria-label="Open patient" onClick={() => void navigate(patientPath(contactId))}>
          <User size={16} aria-hidden />
        </button>
      ) : null}
    </span>
  );
}

interface SyncRow {
  id: string;
  direction: "in" | "out";
  connection: string;
  status: string;
  statusLabel: string;
  at: string;
  message: string;
  orderId: string;
  contactId: string;
  info: string;
  retry: boolean;
}

export function SyncHistoryGrid() {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const log = useQuery({
    queryKey: ["classic", "po", "sync-history", tenant.id],
    retry: false,
    queryFn: async () => {
      const [outbound, inbound, connections] = await Promise.all([
        fetchOutbound(tenant.id, { limit: 200 }),
        fetchInbound(tenant.id, { limit: 200 }),
        fetchConnections(tenant.id, { limit: 200 }),
      ]);
      return { outbound: outbound.rows, inbound: inbound.rows, connections: connections.rows };
    },
  });
  const rows = useMemo((): SyncRow[] => {
    if (!log.data) return [];
    const names = new Map(log.data.connections.map((connection) => [connection.id, connection.name]));
    const out = log.data.outbound.map(
      (message): SyncRow => ({
        id: `out:${message.id}`,
        direction: "out",
        connection: names.get(message.connection_id) ?? "",
        status: message.status,
        statusLabel: OUT_STATUS[message.status] ?? words(message.status),
        at: message.sent_at ?? message.last_attempt_at ?? message.created_at,
        message: message.last_error || message.status_reason,
        orderId: message.record_type === "order" ? (message.record_id ?? "") : "",
        contactId: message.record_type === "contact" ? (message.record_id ?? "") : "",
        info: `Sent: ${words(message.kind)}${message.external_id ? ` (${message.external_id})` : ""}`,
        retry: canRetryOut(message.status),
      }),
    );
    const into = log.data.inbound.map(
      (message): SyncRow => ({
        id: `in:${message.id}`,
        direction: "in",
        connection: names.get(message.connection_id) ?? "",
        status: message.status,
        statusLabel: IN_STATUS[message.status] ?? words(message.status),
        at: message.received_at,
        message: message.status_reason,
        orderId: message.records.order ?? "",
        contactId: message.records.contact ?? "",
        info: `Received: ${words(message.kind)}${message.external_id ? ` (${message.external_id})` : ""}`,
        retry: canRetryIn(message.status),
      }),
    );
    return [...out, ...into].sort((a, b) => b.at.localeCompare(a.at));
  }, [log.data]);
  const orders = useOrdersById(rows.map((row) => row.orderId));
  const contacts = useContacts(rows.map((row) => row.contactId || orders.get(row.orderId)?.contact_id));
  const retry = useMutation({
    mutationFn: async (row: SyncRow) => {
      const id = row.id.slice(row.id.indexOf(":") + 1);
      if (row.direction === "out") await retryOutbound(tenant.id, id);
      else await retryInbound(tenant.id, id);
    },
    onSuccess: () => {
      toast.success("Sent again.");
      void client.invalidateQueries({ queryKey: ["classic", "po", "sync-history", tenant.id] });
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const canRetry = access.canWrite("integrations.change");
  const contactOf = (row: SyncRow) => row.contactId || orders.get(row.orderId)?.contact_id || "";
  const columns: GridColumn<SyncRow>[] = [
    { id: "module", header: "Module", value: (row) => row.connection },
    { id: "syncStatus", header: "Sync Status", value: (row) => row.statusLabel, cell: (row) => <StatusChip status={row.status} label={row.statusLabel} /> },
    { id: "syncOn", header: "Sync On", value: (row) => mdyTime(row.at) },
    { id: "syncMessage", header: "Sync Message", value: (row) => row.message },
    { id: "patientNm", header: "Patient Name", value: (row) => lastFirst(contacts.get(contactOf(row))) },
    { id: "orderNo", header: "Order #", value: (row) => orders.get(row.orderId)?.number ?? "" },
    { id: "orderType", header: "Order Type", value: (row) => words(orders.get(row.orderId)?.order_type) },
    { id: "workflowStatus", header: "WorkFlow Status", value: (row) => STATUS_LABEL[orders.get(row.orderId)?.status ?? ""] ?? "" },
    { id: "info", header: "Info", value: (row) => row.info },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <span className="po-row-actions">
          <OpenButtons orderId={row.orderId} contactId={contactOf(row)} />
          {row.retry && canRetry ? (
            <button type="button" className="cc-icon-button" title="Retry" aria-label="Retry" disabled={retry.isPending} onClick={() => retry.mutate(row)}>
              <RotateCcw size={16} aria-hidden />
            </button>
          ) : null}
        </span>
      ),
    },
  ];
  return (
    <div className="cc-card po-grid-card">
      <DataGrid
        label="Sync History"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        loading={log.isPending}
        error={log.error ? messageOf(log.error) : undefined}
        emptyText="No Rows To Show"
        storageKey="classic.po.syncHistory"
        exportName="Sync History"
      />
    </div>
  );
}

interface SepRow {
  id: string;
  status: string;
  statusLabel: string;
  patient: string;
  contactId: string;
  orderId: string;
  orderNumber: string;
  doctor: string;
  sentAt: string;
  paperKind: string;
  documentType: string;
  decidedBy: string;
  decidedAt: string | null;
}

export function SepStreamGrid() {
  const { tenant } = useWorkspace();
  const stream = useQuery({
    queryKey: ["classic", "po", "sep-stream", tenant.id],
    retry: false,
    queryFn: async () => {
      const [signatures, members] = await Promise.all([fetchSignatures(tenant.id, ""), fetchProMembers(tenant.id, "doctor").catch(() => ({ members: [] }))]);
      return { requests: signatures.requests, members: members.members };
    },
  });
  const rows = useMemo((): SepRow[] => {
    if (!stream.data) return [];
    const doctors = new Map(stream.data.members.map((member) => [member.directory_id, member.directory_name || member.name]));
    return stream.data.requests.map((request) => {
      const doctor = doctors.get(request.doctor_id) ?? "";
      const decided = request.status === "signed" || request.status === "declined";
      return {
        id: request.id,
        status: request.status,
        statusLabel: request.status_label || words(request.status),
        patient: request.paper?.patient_name ?? "",
        contactId: request.paper?.contact_id ?? "",
        orderId: request.order_id,
        orderNumber: request.paper?.order_number ?? "",
        doctor,
        sentAt: request.sent_at,
        paperKind: request.paper?.kind_label ?? "",
        documentType: request.signed_document_id ? "Signed copy" : "Sent for signature",
        decidedBy: decided ? doctor : request.status === "withdrawn" ? "Office" : "",
        decidedAt: request.decided_at,
      };
    });
  }, [stream.data]);
  const orders = useOrdersById(rows.map((row) => row.orderId));
  const columns: GridColumn<SepRow>[] = [
    { id: "status", header: "Status", value: (row) => row.statusLabel, cell: (row) => <StatusChip status={row.status} label={row.statusLabel} /> },
    { id: "patientNm", header: "Patient Name", value: (row) => row.patient },
    { id: "orderNo", header: "Order #", value: (row) => row.orderNumber || orders.get(row.orderId)?.number || "" },
    { id: "orderType", header: "Order Type", value: (row) => words(orders.get(row.orderId)?.order_type) },
    { id: "receivedBy", header: "Received by", value: (row) => row.doctor },
    { id: "receivedDt", header: "Received Date", value: (row) => mdyTime(row.sentAt) },
    { id: "type", header: "Type", value: (row) => row.paperKind },
    { id: "documentType", header: "Document Type", value: (row) => row.documentType },
    { id: "workflowStatus", header: "WorkFlow Status", value: (row) => STATUS_LABEL[orders.get(row.orderId)?.status ?? ""] ?? "" },
    { id: "processedBy", header: "Processed by", value: (row) => row.decidedBy },
    { id: "processedDt", header: "Processed Date", value: (row) => mdyTime(row.decidedAt) },
    { id: "action", header: "Action", sortable: false, filter: false, value: () => "", cell: (row) => <OpenButtons orderId={row.orderId} contactId={row.contactId} /> },
  ];
  return (
    <div className="cc-card po-grid-card">
      <DataGrid
        label="SEP Stream"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        loading={stream.isPending}
        error={stream.error ? messageOf(stream.error) : undefined}
        emptyText="No Rows To Show"
        storageKey="classic.po.sepStream"
        exportName="SEP Stream"
      />
    </div>
  );
}
