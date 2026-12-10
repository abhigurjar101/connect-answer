import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Eye, X } from "lucide-react";
import { useMemo, useState } from "react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import {
  approveBroadcast,
  BROADCAST_STATUS,
  cancelBroadcast,
  fetchBroadcasts,
  fetchMessages,
  MESSAGE_STATUS,
  type Broadcast,
  type Message,
} from "../../../features/messaging/api";
import { messageOf } from "../../../lib/api";
import { Card, DataGrid, Dialog, StatusChip, TextArea, useClassicAccess, useClassicHeader, useClassicToast, type GridColumn } from "../../components";
import { contactName, dateTimeText, phoneText, useContacts, usePeople } from "./common";
import "./chatPortals.css";

/**
 * The old Chat Broadcast History: every batch with its counts. "View" opens the batch's
 * texts, one row a patient (the old "Broadcast History" dialog). A batch waits for another
 * person's approval before it is sent (the new API's rule), so Approve and Cancel sit in
 * the Action column.
 */

const sum = (counts: Record<string, number>, keys: string[]) => keys.reduce((total, key) => total + (counts[key] ?? 0), 0);
const SUCCESS = ["sent", "delivered"];
const FAILURE = ["failed", "blocked", "not_connected", "no_consent", "cancelled"];

export function BroadcastHistoryPage() {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const people = usePeople();
  const [viewing, setViewing] = useState<Broadcast | null>(null);
  const [cancelling, setCancelling] = useState<Broadcast | null>(null);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState("");
  useClassicHeader(useMemo(() => ({ title: "Chat Broadcast History" }), []));

  const broadcasts = useQuery({
    queryKey: ["classic", "broadcasts", tenant.id],
    retry: false,
    queryFn: () => fetchBroadcasts(tenant.id, { limit: 200 }),
  });
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "broadcasts", tenant.id] });
  const approve = useMutation({
    mutationFn: (id: string) => approveBroadcast(tenant.id, id),
    onSuccess: () => {
      toast.success("Broadcast approved. The texts are on their way.");
      refresh();
    },
    onError: (error) => toast.error(messageOf(error)),
  });
  const cancel = useMutation({
    mutationFn: ({ id, why }: { id: string; why: string }) => cancelBroadcast(tenant.id, id, why),
    onSuccess: () => {
      toast.success("Broadcast cancelled.");
      setCancelling(null);
      setReason("");
      refresh();
    },
    onError: (error) => toast.error(messageOf(error)),
  });
  const who = (id: string | null) => people.find((person) => person.user_id === id)?.full_name ?? "";

  const columns: GridColumn<Broadcast>[] = [
    { id: "name", header: "Broadcast Name" },
    { id: "code", header: "Broadcast Code", value: (row) => row.id.slice(0, 8).toUpperCase() },
    { id: "status", header: "Status", value: (row) => BROADCAST_STATUS[row.status] ?? row.status, cell: (row) => <StatusChip status={row.status} label={BROADCAST_STATUS[row.status] ?? row.status} /> },
    { id: "created_by", header: "Created By", value: (row) => who(row.created_by) },
    { id: "created_at", header: "Created On", value: (row) => dateTimeText(row.created_at) },
    { id: "patients", header: "Patient Count", align: "right", value: (row) => row.contact_ids.length },
    { id: "success", header: "Success Count", align: "right", value: (row) => sum(row.counts, SUCCESS) },
    { id: "failure", header: "Failure Count", align: "right", value: (row) => sum(row.counts, FAILURE) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      cell: (row) => (
        <span style={{ display: "inline-flex", gap: 2 }} onClick={(event) => event.stopPropagation()}>
          <button type="button" className="cp-icon-btn" title="View" aria-label={`View ${row.name}`} onClick={() => setViewing(row)}>
            <Eye size={16} aria-hidden />
          </button>
          {row.status === "draft" && access.can("messaging.broadcasts.approve") ? (
            <button type="button" className="cp-icon-btn" title="Approve" aria-label={`Approve ${row.name}`} disabled={approve.isPending} onClick={() => approve.mutate(row.id)}>
              <Check size={16} aria-hidden />
            </button>
          ) : null}
          {row.status === "draft" && access.can("messaging.send") ? (
            <button type="button" className="cp-icon-btn" title="Cancel" aria-label={`Cancel ${row.name}`} onClick={() => setCancelling(row)}>
              <X size={16} aria-hidden />
            </button>
          ) : null}
        </span>
      ),
    },
  ];

  return (
    <Card>
      <DataGrid
        label="Chat Broadcast History"
        columns={columns}
        rows={broadcasts.data?.rows ?? []}
        rowKey={(row) => row.id}
        loading={broadcasts.isPending}
        error={broadcasts.error ? messageOf(broadcasts.error) : undefined}
        storageKey="classic.chatBroadcastHistory"
        exportName="chat-broadcast-history"
      />
      {viewing ? <BatchDialog broadcast={viewing} onClose={() => setViewing(null)} /> : null}
      {cancelling ? (
        <Dialog
          title="Cancel Broadcast"
          onClose={() => setCancelling(null)}
          actions={
            <>
              <button
                type="button"
                className="cc-btn cc-btn-warn"
                disabled={cancel.isPending}
                onClick={() => {
                  if (!reason.trim()) {
                    setReasonError("Reason is Required");
                    return;
                  }
                  setReasonError("");
                  cancel.mutate({ id: cancelling.id, why: reason });
                }}
              >
                Cancel Broadcast
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setCancelling(null)}>
                Close
              </button>
            </>
          }
        >
          <TextArea label="Reason" required rows={3} value={reason} error={reasonError} onChange={(event) => setReason(event.target.value)} />
        </Dialog>
      ) : null}
    </Card>
  );
}

function BatchDialog({ broadcast, onClose }: { broadcast: Broadcast; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const texts = useQuery({
    queryKey: ["classic", "broadcast-texts", tenant.id, broadcast.id],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { record_type: "messaging_broadcast", record_id: broadcast.id, limit: 200 }),
  });
  const contacts = useContacts(broadcast.contact_ids);
  const columns: GridColumn<Message>[] = [
    { id: "name", header: "Patient Name", value: (row) => contactName(row.contact_id ? contacts.get(row.contact_id) : undefined, "") },
    { id: "mobile", header: "Cell Phone#", value: (row) => phoneText(row.address) },
    { id: "status", header: "Status", value: (row) => MESSAGE_STATUS[row.status] ?? row.status },
    { id: "sent_at", header: "Sent On", value: (row) => dateTimeText(row.sent_at) },
    { id: "why", header: "Remarks", value: (row) => row.problem || row.allowed_why || "" },
  ];
  return (
    <Dialog
      title="Broadcast History"
      width={900}
      onClose={onClose}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Close
        </button>
      }
    >
      <p style={{ marginTop: 0 }}>
        <strong>Message:</strong> {broadcast.body}
      </p>
      <DataGrid
        label="Broadcast texts"
        columns={columns}
        rows={texts.data?.rows ?? []}
        rowKey={(row) => row.id}
        loading={texts.isPending}
        error={texts.error ? messageOf(texts.error) : undefined}
        defaultPageSize={10}
        emptyText={broadcast.status === "draft" ? "Nothing is sent until the batch is approved." : undefined}
      />
    </Dialog>
  );
}
