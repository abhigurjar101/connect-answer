import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, History, MessageSquare, Send } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchMessages, MESSAGE_STATUS, type Message } from "../../../../features/messaging/api";
import { fetchPaperHistory, fetchPapers, requestPaper, type Order, type Paper, type PaperMove } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, SelectField, StatusChip, TextField, useClassicAccess, useClassicToast, type GridColumn } from "../../../components";
import { daysOutstanding, DaysCell, orderPath, useOrders } from "../buckets/orderGrid";
import { lastFirst, mdy, mdyTime, phone, todayIso, words } from "../shared/format";
import { useContacts, useLists, usePeople } from "../shared/lookups";
import { doctorName, placeText, useDoctors, type Doctor } from "./doctors";
import { PAPER_KIND, PAPER_STATE, PaperHistoryDialog, PURPOSE } from "./PaperHistory";
import "../buckets/buckets.css";

/**
 * The old Rx/CMN bucket (Dashboard > Rx/CMN): every prescription and CMN of the open and
 * on-hold orders, with the patient, Rx/CMN id, type, status, dates, assignment and doctor.
 * The Action column opens the order, the CMN Audit (history), the communication log, and
 * "Send Request" (fax, portal or by hand). The API lists paperwork per order, so the
 * orders are read first. The doctor's phone, fax, email and place of service come from the
 * directory's doctor with the order's NPI. Bulk Action sends the request for every Rx/CMN
 * in one state at once.
 */

const REQUEST_HOW = [
  { value: "fax", label: "Fax" },
  { value: "portal", label: "Portal" },
  { value: "hand", label: "By Hand" },
];

interface Row {
  paper: Paper;
  order: Order;
}

function RequestDialog({ row, doctor, onClose, onDone }: { row: Row; doctor: Doctor | undefined; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [how, setHow] = useState("fax");
  const send = useMutation({
    mutationFn: () => requestPaper(tenant.id, row.order.id, row.paper.id, how, doctor?.person.id ?? null),
    onSuccess: () => {
      toast.success("Request sent successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Send Request"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={send.isPending} onClick={() => send.mutate()}>
            Send
          </button>
        </>
      }
    >
      <SelectField label="Send By" options={REQUEST_HOW} value={how} onChange={(event) => setHow(event.target.value)} />
      <TextField label="Requested From" readOnly value={doctor ? doctorName(doctor.person) : row.order.prescriber_name} />
      {how === "fax" ? <TextField label="Doctor Fax" readOnly value={phone(doctor?.person.fax)} /> : null}
    </Dialog>
  );
}

/** Bulk Action on Rx/CMN: the request sent, in one way, for every Rx/CMN in one state. */
function BulkDialog({ rows, doctors, onClose, onDone }: { rows: Row[]; doctors: Map<string, Doctor>; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [state, setState] = useState("needed");
  const [how, setHow] = useState("fax");
  const chosen = rows.filter((row) => row.paper.state === state);
  const send = useMutation({
    mutationFn: async () => {
      let failed = 0;
      for (const row of chosen) {
        try {
          await requestPaper(tenant.id, row.order.id, row.paper.id, how, doctors.get(row.order.prescriber_npi)?.person.id ?? null);
        } catch {
          failed += 1;
        }
      }
      return failed;
    },
    onSuccess: (failed) => {
      if (failed) toast.error(`${chosen.length - failed} request(s) sent; ${failed} could not be sent.`);
      else toast.success(`${chosen.length} request(s) sent successfully.`);
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Bulk Action on Rx/CMN"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!chosen.length || send.isPending} onClick={() => send.mutate()}>
            Send Request
          </button>
        </>
      }
    >
      <SelectField
        label="Rx/CMN Status"
        options={[
          { value: "needed", label: PAPER_STATE.needed! },
          { value: "requested", label: `${PAPER_STATE.requested!} (ask again)` },
        ]}
        value={state}
        onChange={(event) => setState(event.target.value)}
      />
      <SelectField label="Send By" options={REQUEST_HOW} value={how} onChange={(event) => setHow(event.target.value)} />
      <p className="cc-field-hint">{chosen.length} Rx/CMN will be requested.</p>
    </Dialog>
  );
}

interface LogRow {
  id: string;
  at: string;
  channel: string;
  what: string;
  status: string;
  by: string;
}

/** The communication of one Rx/CMN: the requests made for it, and the fax, email and text
 *  messages sent about its order. */
function CommunicationDialog({ row, onClose }: { row: Row; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const moves = useQuery({
    queryKey: ["classic", "po", "paper-history", tenant.id, row.paper.id],
    retry: false,
    queryFn: () => fetchPaperHistory(tenant.id, row.order.id, row.paper.id),
  });
  const messages = useQuery({
    queryKey: ["classic", "po", "messages", tenant.id, "order", row.order.id],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { record_type: "order", record_id: row.order.id, limit: 100 }),
  });
  const requests: LogRow[] = (moves.data ?? [])
    .filter((move: PaperMove) => move.action === "requested" || move.action === "reasked")
    .map((move: PaperMove) => ({
      id: `move-${move.at}`,
      at: move.at,
      channel: words(row.paper.requested_how ?? "") || "Request",
      what: words(move.action),
      status: PAPER_STATE[move.to_state] ?? move.to_state,
      by: people.nameOf(move.by_user) || words(move.by_module),
    }));
  const sent: LogRow[] = (messages.data?.rows ?? [])
    .filter((message: Message) => ["fax", "email", "text"].includes(message.channel))
    .map((message: Message) => ({
      id: message.id,
      at: message.sent_at ?? message.created_at,
      channel: words(message.channel),
      what: message.template_key ? words(message.template_key) : words(message.purpose),
      status: MESSAGE_STATUS[message.status] ?? message.status,
      by: people.nameOf(message.sent_by) || words(message.module),
    }));
  const rows = [...requests, ...sent].sort((a, b) => b.at.localeCompare(a.at));
  const columns: GridColumn<LogRow>[] = [
    { id: "at", header: "Date", value: (entry) => mdyTime(entry.at) },
    { id: "channel", header: "Channel" },
    { id: "what", header: "Action" },
    { id: "status", header: "Status" },
    { id: "by", header: "Created By" },
  ];
  const error = moves.error ?? messages.error;
  return (
    <Dialog title="Communication" width={860} onClose={onClose}>
      <DataGrid
        label="Communication"
        columns={columns}
        rows={rows}
        rowKey={(entry) => entry.id}
        loading={moves.isPending || messages.isPending}
        error={error ? messageOf(error) : undefined}
        emptyText="No requests or messages yet."
        defaultPageSize={10}
      />
      <p className="cc-field-hint">
        Last request: {row.paper.requested_how ? `${words(row.paper.requested_how)} on ${mdy(row.paper.requested_at)}` : "none"}, asked again {row.paper.reask_count} time(s).
      </p>
    </Dialog>
  );
}

export function useOrderPapers(orders: Order[]) {
  const { tenant } = useWorkspace();
  const results = useQueries({
    queries: orders.map((order) => ({
      queryKey: ["classic", "po", "papers", tenant.id, order.id],
      retry: false,
      staleTime: 60_000,
      queryFn: async () => {
        try {
          return await fetchPapers(tenant.id, order.id);
        } catch {
          return [] as Paper[];
        }
      },
    })),
  });
  const rows: Row[] = [];
  orders.forEach((order, index) => {
    for (const paper of results[index]?.data ?? []) rows.push({ paper, order });
  });
  return { rows, loading: results.some((result) => result.isPending) };
}

export function CmnBucketPage() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const access = useClassicAccess();
  const lists = useLists();
  const people = usePeople();
  const open = useOrders("open", { status: "open" });
  const hold = useOrders("on_hold", { status: "on_hold" });
  const orders = useMemo(() => [...(open.data?.rows ?? []), ...(hold.data?.rows ?? [])].slice(0, 200), [open.data, hold.data]);
  const papers = useOrderPapers(orders);
  const contacts = useContacts(orders.map((order) => order.contact_id));
  const [history, setHistory] = useState<Row | null>(null);
  const [log, setLog] = useState<Row | null>(null);
  const [request, setRequest] = useState<Row | null>(null);
  const [bulk, setBulk] = useState(false);
  const doctors = useDoctors(orders.map((order) => order.prescriber_npi));
  const doctorOf = (row: Row) => doctors.get(row.order.prescriber_npi);
  const kindOf = (code: string) => {
    const label = lists.labelOf("paperwork_kind", code);
    return label && label !== code ? label : (PAPER_KIND[code] ?? code);
  };
  const canChange = access.canWrite("orders.change");
  const columns: GridColumn<Row>[] = [
    { id: "patientNm", header: "Patient Name", value: (row) => lastFirst(contacts.get(row.order.contact_id)) },
    { id: "cmnRx", header: "Rx/CMN", value: (row) => kindOf(row.paper.kind) },
    { id: "cmnId", header: "Rx/CMN ID", value: (row) => row.paper.id.slice(0, 8).toUpperCase() },
    { id: "orderNo", header: "Order #", value: (row) => row.order.number },
    { id: "type", header: "Type", value: (row) => PURPOSE[row.paper.purpose] ?? row.paper.purpose },
    {
      id: "status",
      header: "Status",
      value: (row) => PAPER_STATE[row.paper.state] ?? row.paper.state,
      cell: (row) => <StatusChip status={row.paper.state} label={PAPER_STATE[row.paper.state]} />,
      filter: { options: Object.values(PAPER_STATE).map((label) => ({ value: label, label })) },
    },
    { id: "cmnDate", header: "Rx/CMN Date", value: (row) => mdy(row.paper.signed_on) },
    { id: "expirationDate", header: "Expiration Date", value: (row) => mdy(row.paper.valid_until) },
    { id: "lastFaxSentDate", header: "Last Fax Sent Date", value: (row) => (row.paper.requested_how === "fax" ? mdy(row.paper.requested_at) : "") },
    { id: "assignedTo", header: "Assigned To", value: (row) => people.nameOf(row.order.assignee_id) },
    { id: "dateNeeded", header: "Date Needed", value: (row) => mdy(row.order.needed_date) },
    { id: "doctor", header: "Doctor", value: (row) => doctorName(doctorOf(row)?.person) || row.order.prescriber_name },
    { id: "doctorPhone", header: "Doctor Phone No", value: (row) => phone(doctorOf(row)?.person.phone), hidden: true },
    { id: "doctorFax", header: "Doctor Fax", value: (row) => phone(doctorOf(row)?.person.fax), hidden: true },
    { id: "doctorMail", header: "Doctor Mail", value: (row) => doctorOf(row)?.person.email ?? "", hidden: true },
    { id: "placeOfService", header: "Place Of Service", value: (row) => placeText(doctorOf(row)?.place), hidden: true },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      width: 140,
      value: () => "",
      cell: (row) => (
        <span className="po-row-actions" onClick={(event) => event.stopPropagation()}>
          <button type="button" className="cc-icon-button" title="Order" aria-label={`Open order ${row.order.number}`} onClick={() => void navigate(orderPath(row.order.id))}>
            <FileText size={16} aria-hidden />
          </button>
          <button type="button" className="cc-icon-button" title="CMN Audit" aria-label={`CMN Audit of ${row.paper.id}`} onClick={() => setHistory(row)}>
            <History size={16} aria-hidden />
          </button>
          <button type="button" className="cc-icon-button" title="Communication" aria-label={`Communication of ${row.paper.id}`} onClick={() => setLog(row)}>
            <MessageSquare size={16} aria-hidden />
          </button>
          {canChange && (row.paper.state === "needed" || row.paper.state === "requested") ? (
            <button type="button" className="cc-icon-button" title="Send Request" aria-label={`Send request for ${row.paper.id}`} onClick={() => setRequest(row)}>
              <Send size={16} aria-hidden />
            </button>
          ) : null}
        </span>
      ),
    },
    {
      id: "daysOutstanding",
      header: "Days Outstanding",
      align: "right",
      width: 110,
      value: (row) => daysOutstanding(row.order),
      cell: (row) => <DaysCell days={daysOutstanding(row.order)} />,
    },
  ];
  const error = open.error ?? hold.error;
  return (
    <div>
      <div className="cc-card po-grid-card">
        <DataGrid
          label="Rx/CMN"
          columns={columns}
          rows={papers.rows}
          rowKey={(row) => row.paper.id}
          loading={open.isPending || hold.isPending || papers.loading}
          error={error ? messageOf(error) : undefined}
          onRowClick={(row) => void navigate(orderPath(row.order.id))}
          storageKey="classic.po.cmns"
          exportName={`Rx-CMN ${todayIso()}`}
        />
      </div>
      <div className="po-actions">
        {canChange ? (
          <button type="button" className="cc-btn cc-btn-accent" title="Bulk Action on Rx/CMN" disabled={!papers.rows.length} onClick={() => setBulk(true)}>
            Bulk Action
          </button>
        ) : null}
      </div>
      {history ? (
        <PaperHistoryDialog orderId={history.order.id} paperId={history.paper.id} title="CMN Audit" onClose={() => setHistory(null)} />
      ) : null}
      {log ? <CommunicationDialog row={log} onClose={() => setLog(null)} /> : null}
      {request ? (
        <RequestDialog
          row={request}
          doctor={doctorOf(request)}
          onClose={() => setRequest(null)}
          onDone={() => void client.invalidateQueries({ queryKey: ["classic", "po", "papers"] })}
        />
      ) : null}
      {bulk ? (
        <BulkDialog rows={papers.rows} doctors={doctors} onClose={() => setBulk(false)} onDone={() => void client.invalidateQueries({ queryKey: ["classic", "po", "papers"] })} />
      ) : null}
    </div>
  );
}
