import { useQuery } from "@tanstack/react-query";
import { Download, Maximize2, MessageSquare, Minimize2, Plus, Table2 } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { emailPatient, fetchDevice, fetchReports, fetchTherapy, fetchWindows, READ_STATUS, type Device, type TherapyDay } from "../../../../features/compliance/api";
import { fetchContact, type Contact } from "../../../../features/contacts/api";
import { downloadDocument, saveFile } from "../../../../features/documents/api";
import { fetchMessages, sendText } from "../../../../features/messaging/api";
import { fetchOrder, type Order } from "../../../../features/orders/api";
import { APPOINTMENT_STATUS, fetchAppointments, MODE } from "../../../../features/scheduling/api";
import { messageOf } from "../../../../lib/api";
import { Dialog, LoadState, PatientHeaderCard, StatusChip, TextArea, TextField, useClassicAccess, useClassicHeader, useClassicToast } from "../../../components";
import { ComplianceHeaderActions, Menu } from "./ComplianceHeader";
import {
  addDaysIso,
  bucketById,
  COMPLIANCE_BASE,
  complianceType,
  exportCsv,
  fetchBucketDevices,
  filterQuery,
  filtersFrom,
  fmtDate,
  fmtDateTime,
  patientName,
  STATUS_LABEL,
  todayIso,
  useBranchNames,
  useDeviceFacts,
  useDeviceRecords,
  useMakerLabels,
  type DeviceFilters,
} from "./data";
import { AddNoteForm, ManualFollowUpDialog } from "./NoteForm";
import { devicePath, DeviceStatusChip, toRows, type ComplianceRow } from "./rows";
import { AppointmentHistoryTab, ChatGroupTab, CommunicationLogTab, FutureOrderTab, NotesTab, ReportTab, type TabProps } from "./tabs";
import "./compliance.css";

/**
 * The old patient compliance dashboard: the bucket's patients on the left, the chosen
 * patient's header and tabs (Report, My Team, External, Notes, Communication Log, Future
 * Order, Appointment History) in the middle, and the patient panel (Conversation, Patient
 * Info) on the right. One row is one monitored device.
 */

interface TabDef {
  id: string;
  label: string;
  permission?: string;
  content: (props: TabProps) => ReactNode;
}

const TABS: TabDef[] = [
  { id: "report", label: "Report", permission: "compliance.see", content: (props) => <ReportTab {...props} /> },
  { id: "myTeam", label: "My Team", permission: "chat.use", content: (props) => <ChatGroupTab {...props} audience="team" /> },
  { id: "external", label: "External", permission: "chat.use", content: (props) => <ChatGroupTab {...props} audience="external" /> },
  { id: "internalNotes", label: "Notes", permission: "workqueue.see", content: (props) => <NotesTab {...props} /> },
  { id: "email", label: "Communication Log", permission: "messaging.see", content: (props) => <CommunicationLogTab {...props} /> },
  { id: "futureOrder", label: "Future Order", content: (props) => <FutureOrderTab {...props} /> },
  { id: "appointmentHistory", label: "Appointment History", permission: "scheduling.see", content: (props) => <AppointmentHistoryTab {...props} /> },
];

export const TAB_IDS = TABS.map((tab) => tab.id);

const SELECT_MSG = "Please select patient or order to view detail.";

/** The Notes tab's add page under a tab address that may carry the filter (`?...`). */
const addPath = (tabAddress: string) => tabAddress.replace(/(\?|$)/, "/add$1");

/** The average of a therapy figure over the days that have it, to one decimal. */
function mean(days: TherapyDay[], pick: (day: TherapyDay) => number | null | undefined): string {
  const values = days.map(pick).filter((value): value is number => typeof value === "number");
  if (!values.length) return "-";
  return (values.reduce((sum, value) => sum + value, 0) / values.length).toFixed(1);
}

/** The old "Send Mail": an email to the patient through Messaging, with its consent rules. */
function SendMailDialog({ device, onClose }: { device: Device; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const STATE: Record<string, string> = {
    sent: "Mail sent successfully.",
    scheduled: "Mail will be sent after the quiet hours.",
    blocked: "The patient has not agreed to email, so nothing was sent.",
    no_address: "The patient has no email address, so nothing was sent.",
  };
  const send = async () => {
    if (!subject.trim() || !body.trim()) return setError("Subject and message are required.");
    setError("");
    setBusy(true);
    try {
      const sent = await emailPatient(tenant.id, device.id, subject, body);
      const text = STATE[sent.status] ?? sent.status;
      if (sent.status === "sent" || sent.status === "scheduled") toast.success(text);
      else toast.error(text);
      onClose();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Send Mail"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn ccm-green" disabled={busy} onClick={() => void send()}>
            Send
          </button>
        </>
      }
    >
      <TextField label="Subject" required maxLength={150} value={subject} onChange={(event) => setSubject(event.target.value)} />
      <TextArea label="Message" required rows={6} maxLength={2000} value={body} error={error} onChange={(event) => setBody(event.target.value)} />
    </Dialog>
  );
}

/* ---------- the device and what it points at ---------- */

function useDeviceView(deviceId: string) {
  const { tenant } = useWorkspace();
  const device = useQuery({
    queryKey: ["classic", "compliance", "device", tenant.id, deviceId],
    enabled: Boolean(deviceId),
    retry: false,
    queryFn: () => fetchDevice(tenant.id, deviceId),
  });
  const contactId = device.data?.contact_id ?? "";
  const orderId = device.data?.order_id ?? "";
  const contact = useQuery({
    queryKey: ["classic", "compliance", "contact", tenant.id, contactId],
    enabled: Boolean(contactId),
    retry: false,
    queryFn: () => fetchContact(tenant.id, contactId),
  });
  const order = useQuery({
    queryKey: ["classic", "compliance", "order", tenant.id, orderId],
    enabled: Boolean(orderId),
    retry: false,
    queryFn: () => fetchOrder(tenant.id, orderId),
  });
  return { device, contact: contact.data, order: order.data };
}

/* ---------- right panel ---------- */

function Pairs({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="ccm-pairs">
      {items.map(([label, value]) => (
        <div key={label} style={{ display: "contents" }}>
          <dt>{label}:</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function PatientInfoPanel({ device }: { device: Device }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const windows = useQuery({ queryKey: ["classic", "compliance", "windows", tenant.id, device.id], retry: false, queryFn: () => fetchWindows(tenant.id, device.id) });
  const appointments = useQuery({
    queryKey: ["classic", "compliance", "appointments", tenant.id, device.order_id],
    enabled: access.can("scheduling.see"),
    retry: false,
    queryFn: () => fetchAppointments(tenant.id, { order_id: device.order_id, limit: 100 }),
  });
  const since = addDaysIso(todayIso(), -30);
  const therapy = useQuery({
    queryKey: ["classic", "compliance", "therapy", tenant.id, device.id, since],
    retry: false,
    queryFn: () => fetchTherapy(tenant.id, device.id, since, todayIso()),
  });
  const reports = useQuery({ queryKey: ["classic", "compliance", "reports", tenant.id, device.id], retry: false, queryFn: () => fetchReports(tenant.id, device.id) });
  const days = therapy.data ?? [];
  const latest = windows.data?.[0];
  const percent = latest && latest.days_required ? Math.min(100, Math.round((latest.days_met / latest.days_required) * 100)) : null;
  const appointment = [...(appointments.data?.rows ?? [])].sort((a, b) => b.starts_at.localeCompare(a.starts_at))[0];
  return (
    <div>
      <strong style={{ display: "block", margin: "8px 0", fontSize: 16 }}>{device.item_code}</strong>
      {appointment ? (
        <section className="ccm-side-card" aria-label="Appointment">
          <h3>Appointment</h3>
          <Pairs
            items={[
              ["Request Type", MODE[appointment.mode] ?? appointment.mode],
              ["Status", APPOINTMENT_STATUS[appointment.status] ?? appointment.status],
              ["Date & Time", `${fmtDateTime(appointment.starts_at)} - ${fmtDateTime(appointment.ends_at).slice(11)}`],
              ["Appt. Booking Type", appointment.purpose],
            ]}
          />
        </section>
      ) : null}
      <section className="ccm-side-card" aria-label="Usage">
        <h3>Usage</h3>
        {percent === null ? (
          <p className="ccm-note-line">No evaluation yet.</p>
        ) : (
          <>
            <div className="ccm-progress" data-low={latest!.result === "not_met" || latest!.result === "at_risk"} role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100} aria-label="Usage">
              <span style={{ width: `${percent}%` }} />
            </div>
            <p className="ccm-note-line">
              {latest!.days_met} of {latest!.days_required} days met ({percent}%), {fmtDate(latest!.window_start)} - {fmtDate(latest!.window_end)}
            </p>
          </>
        )}
      </section>
      <p className="ccm-note-line">{days.length ? `Therapy detail: average of the last ${days.length} days with data.` : "No therapy detail from the maker's system in the last 30 days."}</p>
      <div className="ccm-kpis">
        <section className="ccm-side-card" aria-label="Leakage">
          <h3>Leakage (95th Percentile)</h3>
          <strong>{mean(days, (day) => day.leak_95)}</strong> L/min
        </section>
        <section className="ccm-side-card" aria-label="AHI">
          <h3>AHI (Event Per Hour)</h3>
          <strong>{mean(days, (day) => day.ahi)}</strong>
        </section>
      </div>
      <section className="ccm-side-card" aria-label="Apnea Index">
        <h3>Apnea Index</h3>
        <Pairs
          items={[
            ["Central", mean(days, (day) => day.central_ai)],
            ["Obstructive", mean(days, (day) => day.obstructive_ai)],
            ["Unknown", mean(days, (day) => day.unknown_ai)],
          ]}
        />
      </section>
      <section className="ccm-side-card" aria-label="RERA Index">
        <h3>RERA Index</h3>
        <strong>{mean(days, (day) => day.rera_index)}</strong>
      </section>
      <section className="ccm-side-card" aria-label="Reports">
        <h3>Reports</h3>
        <LoadState loading={reports.isPending} error={reports.error} onRetry={() => void reports.refetch()}>
          {reports.data?.length ? (
            <ul className="ccm-timeline">
              {reports.data.map((report) => (
                <li key={report.id}>
                  <button
                    type="button"
                    className="ccm-link"
                    onClick={() =>
                      void downloadDocument(tenant.id, report.document_id)
                        .then(saveFile)
                        .catch((caught: unknown) => toast.error(messageOf(caught)))
                    }
                  >
                    {report.start && report.end ? `${fmtDate(report.start)} - ${fmtDate(report.end)}` : fmtDateTime(report.created_at)}
                  </button>{" "}
                  · {READ_STATUS[report.read_status] ?? report.read_status}
                </li>
              ))}
            </ul>
          ) : (
            <p className="ccm-note-line">No Records Found.</p>
          )}
        </LoadState>
      </section>
    </div>
  );
}

function ConversationPanel({ device, contact }: { device: Device; contact?: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const messages = useQuery({
    queryKey: ["classic", "compliance", "texts", tenant.id, device.contact_id],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { contact_id: device.contact_id, limit: 100 }),
  });
  const texts = (messages.data?.rows ?? []).filter((message) => message.channel === "sms").sort((a, b) => a.created_at.localeCompare(b.created_at));
  const send = async () => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      await sendText(tenant.id, device.contact_id, text.trim(), "care");
      setText("");
      toast.success("Message sent successfully.");
      await messages.refetch();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div>
      <LoadState loading={messages.isPending} error={messages.error} onRetry={() => void messages.refetch()}>
        {texts.length ? (
          <ul className="ccm-timeline" aria-label="Conversation">
            {texts.map((message) => (
              <li key={message.id} data-in={message.direction === "inbound"}>
                <small>{fmtDateTime(message.sent_at ?? message.created_at)}</small>
                <div style={{ whiteSpace: "pre-wrap" }}>{message.body}</div>
              </li>
            ))}
          </ul>
        ) : (
          <div className="ccm-empty">No messages yet.</div>
        )}
      </LoadState>
      {access.canWrite("messaging.send") && contact?.mobile ? (
        <form
          className="ccm-list-tools"
          onSubmit={(event) => {
            event.preventDefault();
            void send();
          }}
        >
          <input aria-label="Type a message" placeholder="Type a message" value={text} maxLength={1000} onChange={(event) => setText(event.target.value)} />
          <button type="submit" className="cc-btn" disabled={busy || !text.trim()}>
            Send
          </button>
        </form>
      ) : null}
    </div>
  );
}

function SidePanel({ device, contact }: { device: Device; contact?: Contact }) {
  const [tab, setTab] = useState<"conversation" | "info">("info");
  const noMobile = !contact?.mobile;
  return (
    <aside aria-label="Patient panel">
      <div className="ccm-tab-links" role="tablist">
        <a
          href="#conversation"
          role="tab"
          aria-selected={tab === "conversation"}
          aria-current={tab === "conversation" ? "page" : undefined}
          title={noMobile ? "Patient mobile number is invalid or not available." : "Conversation"}
          style={noMobile ? { color: "var(--cc-error)" } : undefined}
          onClick={(event) => {
            event.preventDefault();
            setTab("conversation");
          }}
        >
          <MessageSquare size={14} aria-hidden /> Conversation
        </a>
        <a
          href="#info"
          role="tab"
          aria-selected={tab === "info"}
          aria-current={tab === "info" ? "page" : undefined}
          onClick={(event) => {
            event.preventDefault();
            setTab("info");
          }}
        >
          Patient Info
        </a>
      </div>
      <div className="ccm-tab-body">{tab === "info" ? <PatientInfoPanel device={device} /> : <ConversationPanel device={device} contact={contact} />}</div>
    </aside>
  );
}

/* ---------- middle ---------- */

function PatientHeader({ device, contact, order }: { device: Device; contact?: Contact; order?: Order }) {
  const branches = useBranchNames();
  const makerLabel = useMakerLabels();
  const facts = useDeviceFacts([device]);
  return (
    <PatientHeaderCard
      name={patientName(contact) || "Patient"}
      dateOfBirth={fmtDate(contact?.dob)}
      homePhone={contact?.phone}
      mobile={contact?.mobile}
      email={contact?.email}
      branch={branches.name(device.branch_id)}
      extra={[
        { label: "Compliance Status", value: <DeviceStatusChip status={device.status} /> },
        { label: "Compliance Setup Date", value: fmtDate(device.setup_on) },
        { label: "Device", value: device.item_code },
        { label: "Order #", value: order?.number },
        { label: "Ordering Doctor", value: order?.prescriber_name },
        { label: "Compliance Type", value: complianceType(device) },
        { label: "Manufacturer", value: makerLabel(device.maker) },
        { label: "Technician", value: facts.get(device.id)?.technician },
      ]}
    />
  );
}

export function PatientComplianceView({
  deviceId,
  bucketId,
  tab,
  adding,
  tabPath,
  sideList,
}: {
  deviceId: string;
  bucketId: string;
  tab: string;
  /** The Notes tab's add page is open. */
  adding: boolean;
  tabPath: (tab: string) => string;
  /** The bucket's patient list, on the left. */
  sideList?: ReactNode;
}) {
  const access = useClassicAccess();
  const navigate = useNavigate();
  const view = useDeviceView(deviceId);
  const [expanded, setExpanded] = useState(false);
  const [followUp, setFollowUp] = useState(false);
  const [mailing, setMailing] = useState(false);
  const shownTabs = TABS.filter((item) => !item.permission || access.can(item.permission));
  const current = shownTabs.find((item) => item.id === tab) ?? shownTabs[0];
  const device = view.device.data;
  const showList = Boolean(sideList) && !expanded;

  const middle = !deviceId ? (
    <div className="cc-card ccm-empty">
      <MessageSquare size={64} strokeWidth={1} aria-hidden />
      <p>{SELECT_MSG}</p>
    </div>
  ) : (
    <LoadState loading={view.device.isPending} error={view.device.error} onRetry={() => void view.device.refetch()}>
      {device ? (
        <>
          <PatientHeader device={device} contact={view.contact} order={view.order} />
          <div className="ccm-tabbar">
            <nav className="ccm-tab-links" aria-label="Patient compliance">
              {shownTabs.map((item) => (
                <Link key={item.id} to={tabPath(item.id)} aria-current={item.id === current?.id && !adding ? "page" : undefined}>
                  {item.label}
                </Link>
              ))}
            </nav>
            <Menu label="" name="Add" icon={<Plus size={16} aria-hidden />}>
              {access.canWrite("workqueue.change") ? (
                <button type="button" role="menuitem" onClick={() => void navigate(addPath(tabPath("internalNotes")))}>
                  Notes
                </button>
              ) : null}
              {access.canWrite("chat.use") ? (
                <>
                  <button type="button" role="menuitem" onClick={() => void navigate(tabPath("myTeam"))}>
                    My Team
                  </button>
                  <button type="button" role="menuitem" onClick={() => void navigate(tabPath("external"))}>
                    External
                  </button>
                </>
              ) : null}
              {access.canWrite("compliance.change") ? (
                <button type="button" role="menuitem" onClick={() => setMailing(true)}>
                  Send Mail
                </button>
              ) : null}
              {access.canWrite("compliance.change") && device.status !== "ended" ? (
                <button type="button" role="menuitem" onClick={() => setFollowUp(true)}>
                  Manual Follow-Up
                </button>
              ) : null}
            </Menu>
            <button type="button" className="cc-btn cc-btn-stroked" aria-label={expanded ? "Minimize" : "Maximize"} title={expanded ? "Minimize" : "Maximize"} onClick={() => setExpanded(!expanded)}>
              {expanded ? <Minimize2 size={16} aria-hidden /> : <Maximize2 size={16} aria-hidden />}
            </button>
          </div>
          <div className="ccm-tab-body">
            {adding ? (
              <AddNoteForm contactId={device.contact_id} onDone={() => void navigate(tabPath("internalNotes"))} />
            ) : current ? (
              current.content({ device, contact: view.contact, order: view.order, bucketId, addNotePath: addPath(tabPath("internalNotes")) })
            ) : null}
          </div>
          {followUp ? <ManualFollowUpDialog contactId={device.contact_id} deviceId={device.id} onClose={() => setFollowUp(false)} /> : null}
          {mailing ? <SendMailDialog device={device} onClose={() => setMailing(false)} /> : null}
        </>
      ) : null}
    </LoadState>
  );

  return (
    <div className={`ccm-panels${showList ? "" : " ccm-two"}`} style={expanded ? { gridTemplateColumns: "minmax(0, 1fr)" } : undefined}>
      {showList ? sideList : null}
      <div className="ccm-middle">{middle}</div>
      {device && !expanded ? <SidePanel device={device} contact={view.contact} /> : null}
    </div>
  );
}

/* ---------- left list ---------- */

const SORTS = [
  { value: "daysOutstanding", label: "Days Outstanding" },
  { value: "displayName", label: "Patient Name" },
  { value: "cmplSetupDate", label: "Setup Date" },
];

const PAGE = 25;

function BucketPatientList({ bucketId, deviceId, tab, filters }: { bucketId: string; deviceId: string; tab: string; filters: DeviceFilters }) {
  const { tenant } = useWorkspace();
  const bucket = bucketById(bucketId)!;
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState("daysOutstanding");
  const page = useQuery({
    queryKey: ["classic", "compliance", "bucket-list", tenant.id, bucketId, offset, q, filters],
    retry: false,
    queryFn: () => fetchBucketDevices(tenant.id, bucket, { offset, limit: PAGE, q, filters }),
  });
  const records = useDeviceRecords(page.data?.rows ?? []);
  const rows = useMemo(() => {
    const list = toRows(page.data?.rows ?? [], records.contacts, records.orders, todayIso());
    const by: Record<string, (a: ComplianceRow, b: ComplianceRow) => number> = {
      daysOutstanding: (a, b) => b.days - a.days,
      displayName: (a, b) => a.patient.localeCompare(b.patient),
      cmplSetupDate: (a, b) => b.device.setup_on.localeCompare(a.device.setup_on),
    };
    return [...list].sort(by[sort]);
  }, [page.data, records.contacts, records.orders, sort]);
  const total = page.data?.total ?? 0;
  const exportAll = () =>
    exportCsv(
      `compliance-${bucket.label}`,
      ["Compliance Status", "Patient Name", "DOB", "Order#", "Order Type", "Compliance Setup Date", "Doctor Name", "Phone No", "Days Outstanding"],
      rows.map((row) => [
        STATUS_LABEL[row.device.status] ?? row.device.status,
        row.patient,
        fmtDate(row.contact?.dob),
        row.order?.number ?? "",
        row.order?.order_type ?? "",
        fmtDate(row.device.setup_on),
        row.order?.prescriber_name ?? "",
        row.contact?.mobile || row.contact?.phone || "",
        row.days,
      ]),
    );
  return (
    <section className="ccm-list" aria-label="List">
      <div className="ccm-list-head">
        <span>List</span>
        <span style={{ marginLeft: "auto" }} />
        <button type="button" className="cc-icon-button" title="Export All" aria-label="Export All" onClick={exportAll}>
          <Download size={16} aria-hidden />
        </button>
        <Link className="cc-icon-button" title="Grid View" aria-label="Grid View" to={`${COMPLIANCE_BASE}/complianceList/${bucketId}${filterQuery(filters)}`}>
          <Table2 size={16} aria-hidden />
        </Link>
      </div>
      <form
        className="ccm-list-tools"
        onSubmit={(event) => {
          event.preventDefault();
          setOffset(0);
          setQ(search);
        }}
      >
        <input type="search" aria-label="Search" placeholder="Search" value={search} onChange={(event) => setSearch(event.target.value)} />
        <select aria-label="Sort By" value={sort} onChange={(event) => setSort(event.target.value)}>
          {SORTS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </form>
      <LoadState loading={page.isPending} error={page.error} onRetry={() => void page.refetch()}>
        {rows.length ? (
          <ul>
            {rows.map((row) => (
              <li key={row.id}>
                <Link className="ccm-list-item" to={`${devicePath(bucketId, row.id, tab)}${filterQuery(filters)}`} aria-current={row.id === deviceId ? "true" : undefined}>
                  <span className="ccm-avatar" aria-hidden>
                    {row.patient.slice(0, 1).toUpperCase()}
                  </span>
                  <span className="ccm-item-text">
                    <strong>{row.patient}</strong>
                    <small>
                      {row.device.item_code} · <StatusChip status={row.device.status} label={STATUS_LABEL[row.device.status]} />
                    </small>
                  </span>
                  <span className="ccm-days" title="Days Outstanding">
                    {row.days}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <div className="ccm-empty">No Records Found.</div>
        )}
      </LoadState>
      <div className="ccm-list-foot">
        <span>
          {total ? `${offset + 1} - ${Math.min(offset + PAGE, total)} of ${total}` : "0 of 0"}
        </span>
        <span>
          <button type="button" className="cc-btn cc-btn-stroked" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
            Prev
          </button>{" "}
          <button type="button" className="cc-btn cc-btn-stroked" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>
            Next
          </button>
        </span>
      </div>
    </section>
  );
}

/* ---------- pages ---------- */

/** `patientComplianceDashboard[/:bucketId[/:deviceId[/:tab[/add]]]]` */
export function PatientComplianceDashboard() {
  const { bucketId = "all", deviceId = "", tab = "report" } = useParams();
  const { pathname } = useLocation();
  const [searchParams] = useSearchParams();
  const filters = useMemo(() => filtersFrom(searchParams), [searchParams]);
  const bucket = bucketById(bucketId);
  const header = useMemo(
    () => ({
      title: bucket?.label ?? "Patient Compliance Dashboard",
      actions: <ComplianceHeaderActions bucketId={bucket ? bucketId : undefined} />,
    }),
    [bucket, bucketId],
  );
  useClassicHeader(header);
  if (!bucket) return <div className="cc-alert" data-tone="error">This bucket does not exist.</div>;
  return (
    <PatientComplianceView
      deviceId={deviceId}
      bucketId={bucketId}
      tab={tab}
      adding={pathname.endsWith("/internalNotes/add")}
      tabPath={(next) => `${devicePath(bucketId, deviceId, next)}${filterQuery(filters)}`}
      sideList={<BucketPatientList bucketId={bucketId} deviceId={deviceId} tab={TAB_IDS.includes(tab) ? tab : "report"} filters={filters} />}
    />
  );
}

/** `devices/:deviceId[/:tab]`: one device's compliance, the new UI's device page twin. */
export function DeviceCompliancePage() {
  const { deviceId = "", tab = "report" } = useParams();
  const { pathname } = useLocation();
  const header = useMemo(() => ({ actions: <ComplianceHeaderActions /> }), []);
  useClassicHeader(header);
  return (
    <PatientComplianceView
      deviceId={deviceId}
      bucketId="all"
      tab={tab}
      adding={pathname.endsWith("/internalNotes/add")}
      tabPath={(next) => `${COMPLIANCE_BASE}/devices/${deviceId}/${next}`}
    />
  );
}
