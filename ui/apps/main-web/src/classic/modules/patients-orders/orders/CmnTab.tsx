import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchDocuments } from "../../../../features/documents/api";
import {
  addPaper,
  fetchNeeds,
  fetchPaperHistory,
  fetchPaperMedical,
  fetchPapers,
  receivePaper,
  recertifyPaper,
  rejectPaper,
  requestPaper,
  savePaperMedical,
  signPaper,
  syncPapers,
  type Order,
  type Paper,
  type PaperMove,
  type PaperNeed,
} from "../../../../features/orders/api";
import { downloadDocument, saveFile } from "../../../../features/documents/api";
import { fetchMessages, MESSAGE_STATUS, type Message } from "../../../../features/messaging/api";
import { printPaper } from "../../../../features/orders/orderTypesApi";
import { isNoAccess } from "../../../../lib/access";
import { messageOf } from "../../../../lib/api";
import { DataGrid, DateField, Dialog, FormGrid, LoadState, SelectField, Tabs, TextArea, TextField, useClassicToast, type GridColumn } from "../../../components";
import { mdy, mdyTime, words } from "../shared/format";
import { usePeople } from "../shared/lookups";
import { RecordNotes } from "../shared/RecordNotes";
import { useOrderLists, useRefreshOrder, YES_NO } from "./data";
import { ConjoinDialog } from "./links";

/** The Oxygen Guide Sheet's answers, kept with the CMN's other answers under these names. */
const LPM = "LPM";
const OXYGEN_QA = "Oxygen Guide Sheet QA";
const OXYGEN_KEYS = [LPM, OXYGEN_QA];

/**
 * The old Rx/CMN tab of an order (cmn-rxpo): the order's prescriptions and CMNs with their
 * state, who they were asked from and when, received and signed dates and how long they are
 * valid; "Patient Open CMNs" (what the order still needs); the Rx/CMN popup with its
 * details and actions (request, receive, sign, reject, recertify), the CMN form answers,
 * the billable items, notes, history and communication log (the messages sent about the
 * Rx/CMN). Print files the Rx/CMN form with the order's documents; Conjoin uses one of the
 * order's Rx/CMNs on the patient's other orders.
 */

export const PAPER_STATE: Record<string, string> = { needed: "Needed", requested: "Requested", received: "Received", valid: "Signed and valid", expired: "Expired", rejected: "Rejected" };
const PURPOSE: Record<string, string> = { initial: "Initial", recertification: "Recertification", revision: "Revision" };

function Details({ order, paper, canChange, onDone }: { order: Order; paper: Paper; canChange: boolean; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [how, setHow] = useState("fax");
  const [from, setFrom] = useState(order.prescriber_name);
  const [documentId, setDocumentId] = useState("");
  const [signedOn, setSignedOn] = useState("");
  const [validFrom, setValidFrom] = useState("");
  const [validUntil, setValidUntil] = useState("");
  const [months, setMonths] = useState("");
  const [reason, setReason] = useState("");
  const documents = useQuery({ queryKey: ["classic", "po", "order-documents", tenant.id, order.id], retry: false, queryFn: () => fetchDocuments(tenant.id, { owner_type: "order", owner_id: order.id, limit: 200 }) });
  const act = useMutation({
    mutationFn: (action: "request" | "receive" | "sign" | "reject" | "recertify") => {
      if (action === "request") return requestPaper(tenant.id, order.id, paper.id, how, from.trim() || null);
      if (action === "receive") return receivePaper(tenant.id, order.id, paper.id, documentId);
      if (action === "sign") return signPaper(tenant.id, order.id, paper.id, { signed_on: signedOn, valid_from: validFrom || null, valid_until: validUntil || null, length_of_need_months: months ? Number(months) : null });
      if (action === "reject") return rejectPaper(tenant.id, order.id, paper.id, reason.trim());
      return recertifyPaper(tenant.id, order.id, paper.id);
    },
    onSuccess: (_found, action) => {
      const done: Record<string, string> = { request: "requested", receive: "received", sign: "signed", reject: "rejected", recertify: "recertification started" };
      toast.success(`Rx/CMN ${done[action]}.`);
      refresh();
      onDone();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <div>
      <FormGrid>
        <TextField label="Status" readOnly value={PAPER_STATE[paper.state] ?? words(paper.state)} />
        <TextField label="Purpose" readOnly value={PURPOSE[paper.purpose] ?? words(paper.purpose)} />
        <TextField label="Requested From" readOnly value={paper.requested_from ?? ""} />
        <TextField label="Requested On" readOnly value={mdy(paper.requested_at)} />
        <TextField label="Asked Again" readOnly value={String(paper.reask_count)} />
        <TextField label="Next Ask On" readOnly value={mdy(paper.next_reask_on)} />
        <TextField label="Received On" readOnly value={mdy(paper.received_at)} />
        <TextField label="Doctor Signed Date" readOnly value={mdy(paper.signed_on)} />
        <TextField label="Valid From" readOnly value={mdy(paper.valid_from)} />
        <TextField label="Valid Until" readOnly value={mdy(paper.valid_until)} />
        <TextField label="Length of Need (months)" readOnly value={paper.length_of_need_months == null ? "" : String(paper.length_of_need_months)} />
        {paper.rejected_reason ? <TextField label="Rejected Reason" readOnly value={paper.rejected_reason} /> : null}
      </FormGrid>
      {canChange ? (
        <>
          {["needed", "requested", "expired", "rejected"].includes(paper.state) ? (
            <>
              <h3 className="po-section-title">Request</h3>
              <FormGrid>
                <SelectField
                  label="Send By"
                  options={[
                    { value: "fax", label: "Fax" },
                    { value: "email", label: "Email" },
                    { value: "portal", label: "Portal" },
                    { value: "phone", label: "Phone" },
                    { value: "mail", label: "Mail" },
                  ]}
                  value={how}
                  onChange={(event) => setHow(event.target.value)}
                />
                <TextField label="Requested From" value={from} onChange={(event) => setFrom(event.target.value)} />
              </FormGrid>
              <button type="button" className="cc-btn" disabled={act.isPending} onClick={() => act.mutate("request")}>
                {paper.state === "requested" ? "Ask Again" : "Request"}
              </button>
              <h3 className="po-section-title">Receive</h3>
              <SelectField
                label="Document"
                placeholder="Select"
                options={(documents.data?.rows ?? []).map((row) => ({ value: row.id, label: `${row.title} (${mdy(row.received_at)})` }))}
                value={documentId}
                onChange={(event) => setDocumentId(event.target.value)}
                hint="Upload it on the Documents tab first."
              />
              <button type="button" className="cc-btn" disabled={!documentId || act.isPending} onClick={() => act.mutate("receive")}>
                Receive
              </button>
            </>
          ) : null}
          {paper.state === "received" ? (
            <>
              <h3 className="po-section-title">Sign</h3>
              <FormGrid>
                <DateField label="Doctor Signed Date" required value={signedOn} onChange={(event) => setSignedOn(event.target.value)} />
                <DateField label="Valid From" value={validFrom} onChange={(event) => setValidFrom(event.target.value)} />
                <DateField label="Valid Until" value={validUntil} onChange={(event) => setValidUntil(event.target.value)} />
                <TextField label="Length of Need (months)" inputMode="numeric" value={months} onChange={(event) => setMonths(event.target.value.replace(/\D/g, ""))} />
              </FormGrid>
              <button type="button" className="cc-btn" disabled={!signedOn || act.isPending} onClick={() => act.mutate("sign")}>
                Save Signed
              </button>
              <h3 className="po-section-title">Reject</h3>
              <TextArea label="Reason" rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
              <button type="button" className="cc-btn cc-btn-warn" disabled={!reason.trim() || act.isPending} onClick={() => act.mutate("reject")}>
                Reject
              </button>
            </>
          ) : null}
          {["valid", "expired"].includes(paper.state) ? (
            <div className="po-actions">
              <button type="button" className="cc-btn cc-btn-accent" disabled={act.isPending} onClick={() => act.mutate("recertify")}>
                Recertify
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

function CmnForm({ order, paper, canChange }: { order: Order; paper: Paper; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const medical = useQuery({ queryKey: ["classic", "po", "paper-medical", tenant.id, paper.id], retry: false, queryFn: () => fetchPaperMedical(tenant.id, order.id, paper.id) });
  const [diagnoses, setDiagnoses] = useState("");
  const [answers, setAnswers] = useState<{ question: string; answer: string }[]>([]);
  const [oxygen, setOxygen] = useState<Record<string, string>>({});
  useEffect(() => {
    if (!medical.data) return;
    const kept = medical.data.answers ?? {};
    setDiagnoses((medical.data.diagnoses ?? []).join(", "));
    setAnswers(Object.entries(kept).filter(([question]) => !OXYGEN_KEYS.includes(question)).map(([question, answer]) => ({ question, answer })));
    setOxygen({ [LPM]: kept[LPM] ?? "", [OXYGEN_QA]: kept[OXYGEN_QA] ?? "" });
  }, [medical.data]);
  const save = useMutation({
    mutationFn: () =>
      savePaperMedical(tenant.id, order.id, paper.id, {
        diagnoses: diagnoses
          .split(/[\s,]+/)
          .map((code) => code.trim().toUpperCase())
          .filter(Boolean),
        answers: {
          ...Object.fromEntries(answers.filter((row) => row.question.trim() && !OXYGEN_KEYS.includes(row.question.trim())).map((row) => [row.question.trim(), row.answer])),
          ...Object.fromEntries(Object.entries(oxygen).filter(([, value]) => value.trim())),
        },
      }),
    onSuccess: () => toast.success("Rx/CMN form saved successfully."),
    onError: (caught) => toast.error(messageOf(caught)),
  });
  if (medical.error && isNoAccess(medical.error)) {
    return (
      <div className="cc-alert" data-tone="info">
        {messageOf(medical.error)}
      </div>
    );
  }
  return (
    <LoadState loading={medical.isPending} error={medical.error}>
      <TextField label="ICD Codes" disabled={!canChange} value={diagnoses} onChange={(event) => setDiagnoses(event.target.value)} hint="Comma separated" />
      <h3 className="po-section-title">Questions</h3>
      {answers.map((row, index) => (
        <FormGrid key={index}>
          <TextField
            label="Question"
            disabled={!canChange}
            value={row.question}
            onChange={(event) => setAnswers(answers.map((one, at) => (at === index ? { ...one, question: event.target.value } : one)))}
          />
          <TextField
            label="Answer"
            disabled={!canChange}
            value={row.answer}
            onChange={(event) => setAnswers(answers.map((one, at) => (at === index ? { ...one, answer: event.target.value } : one)))}
          />
        </FormGrid>
      ))}
      {canChange ? (
        <div className="po-actions">
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAnswers([...answers, { question: "", answer: "" }])}>
            Add Question
          </button>
          <button type="button" className="cc-btn" disabled={save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </div>
      ) : null}
      <h3 className="po-section-title">Oxygen Guide Sheet</h3>
      <FormGrid>
        <TextField label="LPM" hint="Liters per minute" inputMode="decimal" maxLength={10} disabled={!canChange} value={oxygen[LPM] ?? ""} onChange={(event) => setOxygen({ ...oxygen, [LPM]: event.target.value })} />
        <SelectField label="Oxygen Guide Sheet QA" placeholder="Select" disabled={!canChange} options={YES_NO} value={oxygen[OXYGEN_QA] ?? ""} onChange={(event) => setOxygen({ ...oxygen, [OXYGEN_QA]: event.target.value })} />
      </FormGrid>
    </LoadState>
  );
}

function History({ order, paper }: { order: Order; paper: Paper }) {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const history = useQuery({ queryKey: ["classic", "po", "paper-history", tenant.id, paper.id], retry: false, queryFn: () => fetchPaperHistory(tenant.id, order.id, paper.id) });
  const columns: GridColumn<PaperMove>[] = [
    { id: "at", header: "Date/Time", value: (row) => mdyTime(row.at) },
    { id: "action", header: "Action", value: (row) => words(row.action) },
    { id: "from_state", header: "From", value: (row) => (row.from_state ? (PAPER_STATE[row.from_state] ?? row.from_state) : "") },
    { id: "to_state", header: "To", value: (row) => PAPER_STATE[row.to_state] ?? row.to_state },
    { id: "note", header: "Note" },
    { id: "by_user", header: "By", value: (row) => people.nameOf(row.by_user) || words(row.by_module) },
  ];
  return <DataGrid label="Rx/CMN history" columns={columns} rows={history.data ?? []} rowKey={(row) => `${row.at}-${row.action}`} loading={history.isPending} error={history.error ? messageOf(history.error) : undefined} emptyText="No history." />;
}

function CommunicationLog({ paper }: { paper: Paper }) {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const messages = useQuery({
    queryKey: ["classic", "po", "paper-messages", tenant.id, paper.id],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { record_type: "order_paper", record_id: paper.id, limit: 200 }),
  });
  const columns: GridColumn<Message>[] = [
    { id: "created_at", header: "Date", value: (row) => mdyTime(row.sent_at ?? row.created_at) },
    { id: "channel", header: "Type", value: (row) => words(row.channel) },
    { id: "address", header: "To / From" },
    { id: "status", header: "Status", value: (row) => MESSAGE_STATUS[row.status] ?? row.status },
    { id: "sent_by", header: "Sent By", value: (row) => people.nameOf(row.sent_by) || row.employee || row.module },
  ];
  return (
    <>
      <DataGrid
        label="Rx/CMN communication log"
        columns={columns}
        rows={messages.data?.rows ?? []}
        rowKey={(row) => row.id}
        loading={messages.isPending}
        error={messages.error ? messageOf(messages.error) : undefined}
        emptyText="No fax, email or text was sent for this Rx/CMN."
      />
      <p className="cc-field-hint">Requests recorded by hand show in the History Log.</p>
    </>
  );
}

function CmnPopup({ order, paper, canChange, onClose }: { order: Order; paper: Paper; canChange: boolean; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const lists = useOrderLists();
  const item = order.items.find((one) => one.id === paper.item_id);
  const print = useMutation({
    mutationFn: () => printPaper(tenant.id, order.id, paper.id),
    onSuccess: async (found) => {
      toast.success("Rx/CMN printed and filed with the order's documents.");
      refresh();
      try {
        saveFile(await downloadDocument(tenant.id, found.document_id));
      } catch {
        // Filed; it can be downloaded from Documents.
      }
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title={`${lists.labelOf("paperwork_kind", paper.kind)}${item ? ` - ${item.code}` : ""}`}
      onClose={onClose}
      width={900}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" disabled={print.isPending} onClick={() => print.mutate()}>
            Print
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <Tabs
        label="Rx/CMN"
        items={[
          { id: "details", label: "Details", content: <Details order={order} paper={paper} canChange={canChange} onDone={onClose} /> },
          { id: "form", label: "Rx/CMN Form", content: <CmnForm order={order} paper={paper} canChange={canChange} /> },
          {
            id: "items",
            label: "Billable Items Associated",
            content: item ? (
              <dl className="po-facts">
                <div>
                  <dt>HCPCS</dt>
                  <dd>{item.code}</dd>
                </div>
                <div>
                  <dt>Qty</dt>
                  <dd>{item.quantity}</dd>
                </div>
                <div>
                  <dt>Modifiers</dt>
                  <dd>{item.modifiers.join(", ")}</dd>
                </div>
              </dl>
            ) : (
              <p className="cc-loading">This Rx/CMN covers the whole order.</p>
            ),
          },
          { id: "notes", label: "Notes", content: <RecordNotes records={[{ type: "order_paper", id: paper.id, tag: "Rx/CMN Note" }]} /> },
          { id: "history", label: "History Log", content: <History order={order} paper={paper} /> },
          {
            id: "communication",
            label: "Communication Log",
            content: <CommunicationLog paper={paper} />,
          },
        ]}
      />
    </Dialog>
  );
}

function AddPaperDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const lists = useOrderLists();
  const [kind, setKind] = useState("");
  const [itemId, setItemId] = useState("");
  const [purpose, setPurpose] = useState("initial");
  const add = useMutation({
    mutationFn: () => addPaper(tenant.id, order.id, kind, itemId || null, purpose),
    onSuccess: () => {
      toast.success("Rx/CMN added successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Add Rx/CMN"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!kind || add.isPending} onClick={() => add.mutate()}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Rx/CMN Type" required placeholder="Select" options={lists.optionsOf("paperwork_kind")} value={kind} onChange={(event) => setKind(event.target.value)} />
        <SelectField label="Product" placeholder="Whole order" options={order.items.map((item) => ({ value: item.id, label: item.code }))} value={itemId} onChange={(event) => setItemId(event.target.value)} />
        <SelectField label="Purpose" options={Object.entries(PURPOSE).map(([value, label]) => ({ value, label }))} value={purpose} onChange={(event) => setPurpose(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

export function CmnTab({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const lists = useOrderLists();
  const [opened, setOpened] = useState<Paper | null>(null);
  const [adding, setAdding] = useState(false);
  const [conjoining, setConjoining] = useState(false);
  const papers = useQuery({ queryKey: ["classic", "po", "order-papers", tenant.id, order.id], retry: false, queryFn: () => fetchPapers(tenant.id, order.id) });
  const needs = useQuery({ queryKey: ["classic", "po", "order-needs", tenant.id, order.id], retry: false, queryFn: () => fetchNeeds(tenant.id, order.id) });
  const sync = useMutation({
    mutationFn: () => syncPapers(tenant.id, order.id),
    onSuccess: () => {
      toast.success("Missing Rx/CMN rows added.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const itemCode = (id: string | null) => order.items.find((item) => item.id === id)?.code ?? "";
  const columns: GridColumn<Paper>[] = [
    { id: "kind", header: "Rx/CMN Type", value: (row) => lists.labelOf("paperwork_kind", row.kind) },
    { id: "item", header: "HCPCS", value: (row) => itemCode(row.item_id) || "All" },
    { id: "purpose", header: "Purpose", value: (row) => PURPOSE[row.purpose] ?? words(row.purpose) },
    { id: "state", header: "Status", value: (row) => PAPER_STATE[row.state] ?? words(row.state) },
    { id: "requested_from", header: "Requested From" },
    { id: "requested_at", header: "Requested On", value: (row) => mdy(row.requested_at) },
    { id: "received_at", header: "Received On", value: (row) => mdy(row.received_at) },
    { id: "signed_on", header: "Signed Date", value: (row) => mdy(row.signed_on) },
    { id: "valid_until", header: "Valid Until", value: (row) => mdy(row.valid_until) },
    { id: "length_of_need_months", header: "LON", align: "right" },
  ];
  const needColumns: GridColumn<PaperNeed>[] = [
    { id: "kind", header: "Rx/CMN Type", value: (row) => lists.labelOf("paperwork_kind", row.kind) },
    { id: "item_code", header: "HCPCS", value: (row) => row.item_code || "All" },
    { id: "origin", header: "Needed By", value: (row) => words(row.origin) },
    { id: "valid", header: "On File", value: (row) => (row.valid ? "Yes" : "No") },
    { id: "expiring", header: "Expiring", value: (row) => (row.expiring ? "Yes" : "") },
  ];
  return (
    <div>
      <section className="po-panel" aria-label="Rx/CMN">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          <span>Rx/CMN</span>
          {canChange ? (
            <span style={{ marginLeft: "auto", display: "inline-flex", gap: 6 }}>
              <button type="button" className="cc-btn cc-btn-stroked po-small" title="Conjoin Rx/CMN with order" onClick={() => setConjoining(true)}>
                Conjoin
              </button>
              <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={sync.isPending} onClick={() => sync.mutate()}>
                Add Missing
              </button>
              <button type="button" className="cc-btn po-small" onClick={() => setAdding(true)}>
                Add Rx/CMN
              </button>
            </span>
          ) : null}
        </div>
        <div className="po-panel-body">
          <DataGrid
            label="Order Rx/CMN"
            columns={columns}
            rows={papers.data ?? []}
            rowKey={(row) => row.id}
            loading={papers.isPending}
            error={papers.error ? messageOf(papers.error) : undefined}
            onRowClick={setOpened}
            emptyText="No Rx/CMN for this order."
            storageKey="classic-order-cmn"
          />
        </div>
      </section>
      <section className="po-panel" aria-label="Patient Open CMNs">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Patient Open CMNs
        </div>
        <div className="po-panel-body">
          <DataGrid
            label="Rx/CMN the order needs"
            columns={needColumns}
            rows={needs.data ?? []}
            rowKey={(row) => `${row.kind}-${row.item_id ?? "all"}`}
            loading={needs.isPending}
            error={needs.error ? messageOf(needs.error) : undefined}
            defaultPageSize={10}
            emptyText="The order needs no Rx/CMN."
          />
        </div>
      </section>
      {opened ? <CmnPopup order={order} paper={opened} canChange={canChange} onClose={() => setOpened(null)} /> : null}
      {adding ? <AddPaperDialog order={order} onClose={() => setAdding(false)} /> : null}
      {conjoining ? <ConjoinDialog order={order} onClose={() => setConjoining(false)} /> : null}

    </div>
  );
}
