import { useMutation, useQuery } from "@tanstack/react-query";
import { History, UserRound } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchTemplates, saveBroadcast } from "../../../features/messaging/api";
import { fetchOrders, STATUS_LABEL, STATUSES, type Order, type OrderSearch } from "../../../features/orders/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, SelectField, TextArea, TextField, useClassicAccess, useClassicToast, type GridColumn } from "../../components";
import { contactName, dateText, listLabel, listOptions, NoData, phoneText, Stepper, useBranches, useContacts, usePeople, useReferenceLists } from "./common";

/** The old Chat Broadcast: filters on the left, then pick patients and write the message. */

export const BROADCAST_LIMIT = 1600;

interface Filters {
  orderType: string;
  status: string;
  branch: string;
  assignee: string;
  owner: string;
  doctor: string;
  /** The patient's status, from the client's patient status list. */
  group: string;
  schedule: ScheduleRange;
}

const NO_FILTERS: Filters = { orderType: "", status: "", branch: "", assignee: "", owner: "", doctor: "", group: "", schedule: "" };

/** "Schedule Date": the order's date needed, by range. */
export type ScheduleRange = "" | "past" | "today" | "week" | "month";

export const SCHEDULE_RANGES: { value: Exclude<ScheduleRange, "">; label: string }[] = [
  { value: "past", label: "Past due" },
  { value: "today", label: "Today" },
  { value: "week", label: "Next 7 days" },
  { value: "month", label: "Next 30 days" },
];

const isoDay = (day: Date) => `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;

/** The needed-date bounds of a range, from today. */
export function scheduleBounds(range: ScheduleRange, today = new Date()): { needed_from?: string; needed_to?: string } {
  const day = (offset: number) => {
    const copy = new Date(today);
    copy.setDate(today.getDate() + offset);
    return isoDay(copy);
  };
  if (range === "past") return { needed_to: day(-1) };
  if (range === "today") return { needed_from: day(0), needed_to: day(0) };
  if (range === "week") return { needed_from: day(0), needed_to: day(7) };
  if (range === "month") return { needed_from: day(0), needed_to: day(30) };
  return {};
}

/** One patient row: the patient and the order that matched the filters. */
interface Pick {
  contactId: string;
  order: Order;
}

export function BroadcastPanel({ onClose }: { onClose: () => void }) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const canSend = access.canWrite("messaging.send");
  const lists = useReferenceLists();
  const branches = useBranches();
  const people = usePeople();

  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [searched, setSearched] = useState<Filters | null>(null);
  const [step, setStep] = useState(0);
  const [chosen, setChosen] = useState<string[]>([]);
  const [template, setTemplate] = useState("");
  const [name, setName] = useState(() => `Broadcast ${new Date().toLocaleString("en-US")}`);
  const [body, setBody] = useState("");
  const [problem, setProblem] = useState("");
  const [saved, setSaved] = useState(false);

  const orders = useQuery({
    queryKey: ["classic", "broadcast-orders", tenant.id, searched],
    enabled: searched !== null,
    retry: false,
    queryFn: () => {
      const search: OrderSearch = { limit: 200 };
      if (searched?.orderType) search.order_type = searched.orderType;
      if (searched?.status) search.status = searched.status;
      if (searched?.branch) search.branch_id = searched.branch;
      if (searched?.assignee) search.assignee_id = searched.assignee;
      if (searched?.owner) search.owner_id = searched.owner;
      if (searched?.doctor.trim()) search.prescriber = searched.doctor.trim();
      Object.assign(search, scheduleBounds(searched?.schedule ?? ""));
      return fetchOrders(tenant.id, search);
    },
  });
  const picks = useMemo(() => {
    const seen = new Map<string, Pick>();
    for (const order of orders.data?.rows ?? []) if (!seen.has(order.contact_id)) seen.set(order.contact_id, { contactId: order.contact_id, order });
    return [...seen.values()];
  }, [orders.data]);
  const loaded = useContacts(picks.map((pick) => pick.contactId));
  const contacts = loaded;
  // The patient group is the patient's status, so it is applied once the patients load.
  const shownPicks = searched?.group ? picks.filter((pick) => loaded.get(pick.contactId)?.status === searched.group) : picks;
  const templates = useQuery({
    queryKey: ["classic", "text-templates", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchTemplates(tenant.id).catch(() => []),
  });
  const textTemplates = (templates.data ?? []).filter((item) => item.channel === "text");

  const send = useMutation({
    mutationFn: () => saveBroadcast(tenant.id, { name: name.trim(), body: body.trim(), purpose: "care", contact_ids: chosen }),
    onSuccess: () => {
      setSaved(true);
      toast.success("Broadcast saved. Another person approves it before it is sent.");
    },
    onError: (error) => toast.error(messageOf(error)),
  });

  const toggle = (id: string) => setChosen(chosen.includes(id) ? chosen.filter((other) => other !== id) : [...chosen, id]);
  const allChosen = shownPicks.length > 0 && shownPicks.every((pick) => chosen.includes(pick.contactId));

  const columns: GridColumn<Pick>[] = [
    {
      id: "select",
      header: "",
      width: 40,
      sortable: false,
      filter: false,
      cell: (pick) => (
        <input
          type="checkbox"
          aria-label={`Select ${contactName(contacts.get(pick.contactId))}`}
          checked={chosen.includes(pick.contactId)}
          onChange={() => toggle(pick.contactId)}
          onClick={(event) => event.stopPropagation()}
        />
      ),
    },
    { id: "name", header: "Patient Name", value: (pick) => contactName(contacts.get(pick.contactId), "…") },
    { id: "mobile", header: "Cell Phone#", value: (pick) => phoneText(contacts.get(pick.contactId)?.mobile) },
    { id: "type", header: "Type", value: (pick) => (contacts.get(pick.contactId)?.label || "Patient") },
    { id: "orderType", header: "Order Type", value: (pick) => listLabel(lists, "order_type", pick.order.order_type, "orders") },
    { id: "status", header: "Workflow Status", value: (pick) => STATUS_LABEL[pick.order.status] ?? pick.order.status },
    { id: "branch", header: "Branch Office", value: (pick) => branches.find((branch) => branch.id === pick.order.branch_id)?.name ?? "" },
    { id: "assignee", header: "Assign To", value: (pick) => people.find((person) => person.user_id === pick.order.assignee_id)?.full_name ?? "" },
    { id: "owner", header: "Order Owner", value: (pick) => people.find((person) => person.user_id === pick.order.owner_id)?.full_name ?? "" },
    { id: "doctor", header: "Ordering Doctor", value: (pick) => pick.order.prescriber_name },
    { id: "schedule", header: "Schedule Date", value: (pick) => dateText(pick.order.needed_date) },
  ];

  const firstName = chosen[0] ? contactName(contacts.get(chosen[0]), "") : "";
  const preview = body.replace(/\{\{\s*(first_name|name)\s*\}\}/g, firstName);

  const submit = () => {
    if (!body.trim()) {
      setProblem("Text Message is Required");
      return;
    }
    if (!/\bstop\b/i.test(body)) {
      setProblem('Say how to stop, such as "Reply STOP to opt out."');
      return;
    }
    if (!name.trim()) {
      setProblem("Broadcast Name is Required");
      return;
    }
    setProblem("");
    send.mutate();
  };

  return (
    <div className="cp-broadcast">
      <section className="cp-filters" aria-label="Broadcast filters">
        <div className="cp-filters-head">
          <h2>Broadcast</h2>
          <button type="button" className="cp-icon-btn" title="Batches" aria-label="Batches" onClick={() => void navigate("/classic/chatDashboard/broadcastHistory")}>
            <History size={18} aria-hidden />
          </button>
          <button type="button" className="cp-icon-btn" title="Patient Dashboard" aria-label="Patient Dashboard" onClick={onClose}>
            <UserRound size={18} aria-hidden />
          </button>
        </div>
        <div className="cp-filters-title">Type</div>
        <div className="cp-filters-body">
          <SelectField
            label="Order Type"
            placeholder="Select"
            options={listOptions(lists, "order_type", "orders")}
            value={filters.orderType}
            onChange={(event) => setFilters({ ...filters, orderType: event.target.value })}
          />
          <SelectField
            label="Workflow Status"
            placeholder="Select"
            options={STATUSES.map((status) => ({ value: status, label: STATUS_LABEL[status] ?? status }))}
            value={filters.status}
            onChange={(event) => setFilters({ ...filters, status: event.target.value })}
          />
          <SelectField
            label="Branch Office"
            placeholder="Select"
            options={branches.map((branch) => ({ value: branch.id, label: branch.name }))}
            value={filters.branch}
            onChange={(event) => setFilters({ ...filters, branch: event.target.value })}
          />
          <SelectField
            label="Order Assign To"
            placeholder="Select"
            options={people.map((person) => ({ value: person.user_id, label: person.full_name || person.email }))}
            value={filters.assignee}
            onChange={(event) => setFilters({ ...filters, assignee: event.target.value })}
          />
          <SelectField
            label="Order Owner"
            placeholder="Select"
            options={people.map((person) => ({ value: person.user_id, label: person.full_name || person.email }))}
            value={filters.owner}
            onChange={(event) => setFilters({ ...filters, owner: event.target.value })}
          />
          <TextField
            label="Ordering Doctor"
            hint="Part of the name, or the NPI"
            maxLength={100}
            value={filters.doctor}
            onChange={(event) => setFilters({ ...filters, doctor: event.target.value })}
          />
          <SelectField
            label="Patient Group"
            placeholder="Select"
            options={listOptions(lists, "patient_status", "intake")}
            value={filters.group}
            onChange={(event) => setFilters({ ...filters, group: event.target.value })}
          />
          <SelectField
            label="Schedule Date"
            placeholder="Select"
            options={SCHEDULE_RANGES}
            value={filters.schedule}
            onChange={(event) => setFilters({ ...filters, schedule: event.target.value as ScheduleRange })}
          />
        </div>
        <div className="cp-filters-foot">
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={!canSend || orders.isFetching}
            onClick={() => {
              setSearched({ ...filters });
              setChosen([]);
              setStep(0);
              setSaved(false);
            }}
          >
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setFilters(NO_FILTERS);
              setSearched(null);
              setChosen([]);
            }}
          >
            Clear
          </button>
        </div>
      </section>

      <section className="cp-right" aria-label="Broadcast">
        {searched === null ? <NoData text="Please select the filter criteria and click on search to view the data." /> : null}
        {searched !== null && saved ? (
          <div className="cp-step-body" style={{ maxWidth: 720, margin: "24px auto" }}>
            <h3 style={{ textAlign: "center" }}>Summary</h3>
            <p className="cp-success-text">
              <strong>
                You have successfully created a batch with {chosen.length} patients and the message would be as mentioned below. (Placeholders are replaced with 1st
                patient&apos;s information for your preview purpose)
              </strong>
            </p>
            <div style={{ borderBottom: "1px solid var(--cc-border)" }}>
              <strong>Message :</strong>
            </div>
            <p>{preview}</p>
            <p className="cc-field-hint">Nothing is sent until another person approves the batch in Batches.</p>
          </div>
        ) : null}
        {searched !== null && !saved ? (
          <>
            <Stepper
              steps={[{ label: "Patient Selection", done: chosen.length > 0 }, { label: "Broadcast Message" }]}
              current={step}
              onSelect={(index) => {
                if (index === 0 || chosen.length) setStep(index);
              }}
            />
            {step === 0 ? (
              <>
                <div className="cp-step-body">
                  <DataGrid
                    label="Patients"
                    columns={columns}
                    rows={shownPicks}
                    rowKey={(pick) => pick.contactId}
                    loading={orders.isPending}
                    error={orders.error ? messageOf(orders.error) : undefined}
                    onRowClick={(pick) => toggle(pick.contactId)}
                    toolbar={
                      <label className="cc-check">
                        <input type="checkbox" checked={allChosen} onChange={() => setChosen(allChosen ? [] : shownPicks.map((pick) => pick.contactId))} />
                        <span>Select all ({chosen.length} selected)</span>
                      </label>
                    }
                  />
                </div>
                <div className="cp-step-actions">
                  <button type="button" className="cc-btn cc-btn-accent" disabled={!canSend || !chosen.length} onClick={() => setStep(1)}>
                    Next
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="cp-step-body cp-columns">
                  <div>
                    <strong className="cp-title-text" style={{ color: "inherit" }}>
                      Select from template or type a message to broadcast
                    </strong>
                    <TextField label="Broadcast Name" required value={name} onChange={(event) => setName(event.target.value)} />
                    <SelectField
                      label="Template Type"
                      placeholder="Select"
                      options={textTemplates.map((item) => ({ value: `${item.owner}/${item.key}`, label: item.label }))}
                      value={template}
                      onChange={(event) => {
                        setTemplate(event.target.value);
                        const found = textTemplates.find((item) => `${item.owner}/${item.key}` === event.target.value);
                        if (found) setBody(found.body.slice(0, BROADCAST_LIMIT));
                      }}
                    />
                    <TextArea
                      label="Text Message"
                      required
                      rows={12}
                      maxLength={BROADCAST_LIMIT}
                      value={body}
                      error={problem}
                      onChange={(event) => setBody(event.target.value)}
                    />
                    <span className="cp-counter-text">
                      {body.length}/{BROADCAST_LIMIT}
                    </span>
                  </div>
                  <fieldset className="cp-preview">
                    <legend>Preview</legend>
                    <p>
                      <strong className="cp-accent">You have selected total {chosen.length} patients to send a broadcast message.</strong>
                    </p>
                    {body ? (
                      <>
                        <p>
                          <strong>
                            Preview of the message which will go out to patient is below (Placeholders are replaced with 1st patient&apos;s information for your
                            preview purpose):
                          </strong>
                        </p>
                        <p style={{ whiteSpace: "pre-wrap" }}>{preview}</p>
                      </>
                    ) : null}
                  </fieldset>
                </div>
                <div className="cp-step-actions">
                  <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setStep(0)}>
                    Back
                  </button>
                  <button type="button" className="cc-btn cc-btn-accent" disabled={!canSend || send.isPending} onClick={submit}>
                    Send
                  </button>
                </div>
              </>
            )}
          </>
        ) : null}
      </section>
    </div>
  );
}
