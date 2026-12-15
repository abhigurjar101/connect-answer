import { useQuery } from "@tanstack/react-query";
import { FileSearch, MessageCircleQuestion } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { saveBlob } from "../../../../lib/api";
import {
  embedBiReport,
  exportReport,
  fetchBiReports,
  fetchDashboards,
  fetchDashboardValues,
  fetchReport,
  fetchReports,
  missing,
  OWNER,
  runReport,
  tileTotal,
  type BiEmbed,
  type Report,
  type ReportColumn,
  type Row,
  type RunResult,
} from "../../../../features/reporting/api";
import { guarded } from "../../../../lib/access";
import { apiCall, messageOf } from "../../../../lib/api";
import {
  DataGrid,
  FormGrid,
  LoadState,
  SelectField,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import { dateText, dateTimeText, NoData, Panel } from "../shared";
import { ReportTree, type TreeGroup } from "./ReportTree";

/** Report > Business Intelligence, CA Report and Power BI Report. */

const PICK = "Select appropriate option to populate report.";

/* ---------- CA Report ---------- */

/** The reports grouped as the old sidebar was: "Billing Report", "Order Report", ... */
export function groupReports(reports: Report[]): TreeGroup[] {
  const groups = new Map<string, TreeGroup>();
  for (const report of reports) {
    if (report.counter) continue;
    const name = OWNER[report.owner] ?? report.owner;
    const group = groups.get(report.owner) ?? {
      id: report.owner,
      label: `${name.replace(/s$/, "")} Report`,
      items: [],
    };
    group.items.push({
      id: report.id,
      label: report.title,
      hint: report.description,
    });
    groups.set(report.owner, group);
  }
  return [...groups.values()];
}

/** A cell in its column's own type. Money is the API's minor units (cents). */
export function cellText(column: ReportColumn, value: Row[string]): string {
  if (value === null || value === undefined) return "";
  switch (column.type) {
    case "money":
      return typeof value === "number"
        ? (value / 100).toLocaleString("en-US", {
            style: "currency",
            currency: "USD",
          })
        : String(value);
    case "date":
      return dateText(String(value));
    case "datetime":
      return dateTimeText(String(value));
    default:
      return String(value);
  }
}

function ReportFilter({ report }: { report: Report }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const [values, setValues] = useState<Record<string, string>>({});
  const [result, setResult] = useState<RunResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ask = { params: values, columns: [], sort: "", descending: false };

  const search = async () => {
    const lacking = missing(report, values);
    if (lacking.length) {
      setError(
        `${lacking.join(", ")} ${lacking.length === 1 ? "is" : "are"} required.`,
      );
      return;
    }
    setBusy(true);
    setError("");
    try {
      setResult(await runReport(tenant.id, report, ask, 0, 500));
    } catch (failure) {
      setResult(null);
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  };

  const download = async () => {
    try {
      saveBlob(await exportReport(tenant.id, report, ask));
    } catch (failure) {
      toast.error(messageOf(failure));
    }
  };

  const columns: GridColumn<Row & { __key: string }>[] = (
    result?.columns ?? report.columns
  ).map((column) => ({
    id: column.name,
    header: column.label,
    value: (row) => {
      const value = row[column.name];
      return typeof value === "number" ||
        typeof value === "string" ||
        typeof value === "boolean"
        ? value
        : null;
    },
    cell: (row) => cellText(column, row[column.name] ?? null),
    align:
      column.type === "money" || column.type === "integer"
        ? "right"
        : undefined,
  }));
  const rows = (result?.rows ?? []).map((row, index) => ({
    ...row,
    __key: String(index),
  }));

  return (
    <>
      <form
        noValidate
        className="cr-panel"
        aria-label={`${report.title} filter`}
        onSubmit={(event) => {
          event.preventDefault();
          void search();
        }}
      >
        <div className="cr-panel-title">
          <FileSearch size={18} aria-hidden />
          <span>{report.title}</span>
        </div>
        {report.description ? (
          <p className="cc-field-hint">{report.description}</p>
        ) : null}
        {error ? (
          <div className="cc-alert" data-tone="error" role="alert">
            {error}
          </div>
        ) : null}
        <FormGrid>
          {report.params.map((param) =>
            param.type === "choice" ? (
              <SelectField
                key={param.name}
                label={param.label}
                required={param.required}
                placeholder="Select"
                options={param.choices.map((choice) => ({
                  value: choice,
                  label: choice,
                }))}
                value={values[param.name] ?? ""}
                onChange={(event) =>
                  setValues({ ...values, [param.name]: event.target.value })
                }
              />
            ) : (
              <TextField
                key={param.name}
                label={param.label}
                required={param.required}
                type={
                  param.type === "date"
                    ? "date"
                    : param.type === "integer"
                      ? "number"
                      : "text"
                }
                value={values[param.name] ?? ""}
                onChange={(event) =>
                  setValues({ ...values, [param.name]: event.target.value })
                }
              />
            ),
          )}
        </FormGrid>
        <div className="cr-filter-actions">
          <button
            type="submit"
            className="cc-btn cc-btn-accent"
            disabled={busy}
          >
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setValues({});
              setResult(null);
              setError("");
            }}
          >
            Clear
          </button>
        </div>
      </form>
      {result ? (
        <Panel>
          <DataGrid
            label={report.title}
            columns={columns}
            rows={rows}
            rowKey={(row) => row.__key}
            exportName={report.id.replace(/\./g, "-")}
            toolbar={
              <span>
                {result.total.toLocaleString()} rows
                {result.total > rows.length
                  ? ` (first ${rows.length} shown)`
                  : ""}
                {access.can("reporting.export") ? (
                  <>
                    {" "}
                    <button
                      type="button"
                      className="cc-btn cc-btn-stroked"
                      onClick={() => void download()}
                    >
                      Export
                    </button>
                  </>
                ) : null}
              </span>
            }
          />
        </Panel>
      ) : (
        <NoData text={PICK} />
      )}
    </>
  );
}

export function CaReportPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const { reportId = "" } = useParams();
  const reports = useQuery({
    queryKey: ["classic", "crm-reports", "reports", tenant.id],
    retry: false,
    queryFn: () => fetchReports(tenant.id),
  });
  const report = useQuery({
    queryKey: ["classic", "crm-reports", "report", tenant.id, reportId],
    enabled: Boolean(reportId),
    retry: false,
    queryFn: () => fetchReport(tenant.id, reportId),
  });
  return (
    <LoadState
      loading={reports.isPending}
      error={reports.error}
      onRetry={() => void reports.refetch()}
    >
      <div className="cr-split">
        <ReportTree
          label="Reports"
          groups={groupReports(reports.data ?? [])}
          selected={reportId}
          onSelect={(id) =>
            void navigate(`/classic/report/ca/${encodeURIComponent(id)}`)
          }
        />
        <div className="cr-viewer">
          {reportId ? (
            <LoadState loading={report.isPending} error={report.error}>
              {report.data ? (
                <ReportFilter key={report.data.id} report={report.data} />
              ) : null}
            </LoadState>
          ) : (
            <NoData text={PICK} />
          )}
        </div>
      </div>
    </LoadState>
  );
}

/* ---------- Business Intelligence ---------- */

function DashboardView({ id, title }: { id: string; title: string }) {
  const { tenant } = useWorkspace();
  const values = useQuery({
    queryKey: ["classic", "crm-reports", "dashboard-values", tenant.id, id],
    retry: false,
    queryFn: () => fetchDashboardValues(tenant.id, id),
  });
  return (
    <Panel title={title}>
      <LoadState
        loading={values.isPending}
        error={values.error}
        onRetry={() => void values.refetch()}
      >
        {values.data && values.data.tiles.length ? (
          <div className="cr-tiles">
            {values.data.tiles
              .filter((tile) => tile.shown)
              .map((tile, index) => (
                <div key={`${tile.report_id}-${index}`} className="cr-tile">
                  <span>{tile.title || tile.report_id}</span>
                  {tile.error ? (
                    <span className="cc-field-error">{tile.error}</span>
                  ) : (
                    <>
                      <span
                        className="cr-tile-count"
                        aria-label={`${tile.title || tile.report_id}: ${tileTotal(tile)}`}
                      >
                        {tileTotal(tile).toLocaleString()}
                      </span>
                      {tile.buckets.length > 1
                        ? tile.buckets.map((bucket) => (
                            <span
                              key={bucket.bucket}
                              className="cr-tile-bucket"
                            >
                              <span>{bucket.bucket}</span>
                              <span>{bucket.value.toLocaleString()}</span>
                            </span>
                          ))
                        : null}
                    </>
                  )}
                </div>
              ))}
          </div>
        ) : (
          <NoData text="This dashboard has no tiles yet." />
        )}
      </LoadState>
    </Panel>
  );
}

export function BiPage() {
  const { tenant } = useWorkspace();
  const [selected, setSelected] = useState("");
  const [asking, setAsking] = useState(false);
  const dashboards = useQuery({
    queryKey: ["classic", "crm-reports", "dashboards", tenant.id],
    retry: false,
    queryFn: () => fetchDashboards(tenant.id, { limit: 200 }),
  });
  const rows = dashboards.data?.rows ?? [];
  const groups: TreeGroup[] = [
    {
      id: "shared",
      label: "Shared Dashboards",
      items: rows
        .filter((row) => row.shared)
        .map((row) => ({ id: row.id, label: row.name })),
    },
    {
      id: "mine",
      label: "My Dashboards",
      items: rows
        .filter((row) => !row.shared)
        .map((row) => ({ id: row.id, label: row.name })),
    },
  ];
  const chosen = rows.find((row) => row.id === selected);
  return (
    <LoadState
      loading={dashboards.isPending}
      error={dashboards.error}
      onRetry={() => void dashboards.refetch()}
    >
      <div className="cr-split">
        <ReportTree
          label="Dashboards"
          groups={groups}
          selected={selected}
          onSelect={(id) => {
            setSelected(id);
            setAsking(false);
          }}
          empty="No dashboard found."
          extra={
            <button
              type="button"
              className="cr-tree-control"
              onClick={() => {
                setAsking(true);
                setSelected("");
              }}
            >
              <MessageCircleQuestion size={16} aria-hidden />
              <span>Ask a Reporting Question</span>
            </button>
          }
        />
        <div className="cr-viewer">
          {asking ? (
            <AskQuestion />
          ) : chosen ? (
            <DashboardView key={chosen.id} id={chosen.id} title={chosen.name} />
          ) : (
            <NoData text={PICK} />
          )}
        </div>
      </div>
    </LoadState>
  );
}

/* ---------- Ask a Reporting Question ---------- */

interface CopilotMessage {
  id: string;
  role: "person" | "copilot";
  text: string;
  at: string;
  citations: { record_type: string; record_id: string; label: string }[];
}

/** A question about the organization's records, answered by the copilot: it reads only
 *  what the person may already see and names the records it used. */
const askCopilot = (tenantId: string, question: string, conversationId: string | null) =>
  guarded("copilot.use", "asking reporting questions", () =>
    apiCall<{
      conversation: { id: string };
      question: CopilotMessage;
      answer: CopilotMessage;
    }>(`/tenants/${tenantId}/copilot/ask`, {
      method: "POST",
      body: { question, conversation_id: conversationId },
    }),
  );

function AskQuestion() {
  const { tenant } = useWorkspace();
  const [question, setQuestion] = useState("");
  const [conversation, setConversation] = useState<string | null>(null);
  const [messages, setMessages] = useState<CopilotMessage[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ask = async () => {
    const text = question.trim();
    if (!text) return;
    setBusy(true);
    setError("");
    try {
      const found = await askCopilot(tenant.id, text, conversation);
      setConversation(found.conversation.id);
      setMessages((list) => [...list, found.question, found.answer]);
      setQuestion("");
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Panel title="Ask a Reporting Question">
      <form
        noValidate
        aria-label="Ask a Reporting Question"
        onSubmit={(event) => {
          event.preventDefault();
          void ask();
        }}
      >
        {error ? (
          <div className="cc-alert" data-tone="error" role="alert">
            {error}
          </div>
        ) : null}
        {messages.length ? (
          <ul className="cr-comments" aria-label="Answers">
            {messages.map((message) => (
              <li key={message.id}>
                <b>{message.role === "person" ? "You" : "Answer"}</b>{" "}
                <span className="cr-mail-item-time">{dateTimeText(message.at)}</span>
                <div className="cr-mail-body">{message.text}</div>
                {message.citations.length ? (
                  <div className="cr-mail-item-time">
                    From: {message.citations.map((citation) => citation.label).join(", ")}
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
        <TextArea
          label="It's Simple...Type Your Question and Smarten Up!"
          rows={2}
          maxLength={1000}
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
        />
        <div className="cr-filter-actions">
          <button
            type="submit"
            className="cc-btn cc-btn-accent"
            disabled={busy || !question.trim()}
          >
            {busy ? "Asking..." : "Ask"}
          </button>
          {conversation ? (
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              onClick={() => {
                setConversation(null);
                setMessages([]);
              }}
            >
              New Question
            </button>
          ) : null}
        </div>
      </form>
    </Panel>
  );
}

/* ---------- Power BI Report ---------- */

/** The report in Power BI's own frame. The short-lived token is handed to the frame by
 *  message, the way Power BI's embedding library does, never put in the address. */
function BiFrame({ embed }: { embed: BiEmbed }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const local = embed.embed_url === "about:blank";
  useEffect(() => {
    const target = frame.current;
    if (!target || local) return;
    const send = () => {
      target.contentWindow?.postMessage(
        {
          method: "POST",
          url: "/report/load",
          headers: { "x-sdk-type": "js", "x-sdk-wrapper": "none", id: crypto.randomUUID() },
          body: {
            accessToken: embed.token,
            tokenType: 1,
            id: embed.report_id,
            embedUrl: embed.embed_url,
            settings: { filterPaneEnabled: false },
          },
        },
        new URL(embed.embed_url).origin,
      );
    };
    target.addEventListener("load", send);
    return () => target.removeEventListener("load", send);
  }, [embed, local]);
  if (local)
    return (
      <NoData text="This is a made-up report for trying the screen; no Power BI account is connected." />
    );
  return (
    <iframe
      ref={frame}
      title="Power BI report"
      src={embed.embed_url}
      style={{ width: "100%", height: "70vh", border: 0 }}
    />
  );
}

/** The old Power BI page: the organization's Power BI reports, shown view-only. Each
 *  opening asks the server for a short-lived token. When no Power BI account is set up,
 *  the page gives the API's answer. */
export function PowerBiPage() {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [selected, setSelected] = useState("");
  const [embed, setEmbed] = useState<BiEmbed | null>(null);
  const reports = useQuery({
    queryKey: ["classic", "crm-reports", "power-bi", tenant.id],
    retry: false,
    queryFn: () => fetchBiReports(tenant.id),
  });
  const open = useQuery({
    queryKey: ["classic", "crm-reports", "power-bi-embed", tenant.id, selected],
    enabled: Boolean(selected),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    queryFn: () => embedBiReport(tenant.id, selected),
  });
  useEffect(() => {
    if (open.data) setEmbed(open.data);
  }, [open.data]);
  useEffect(() => {
    if (open.error) toast.error(messageOf(open.error));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open.error]);
  const items = (reports.data?.reports ?? []).map((report) => ({
    id: report.report_id,
    label: report.name,
  }));
  const chosen = items.find((item) => item.id === selected);
  return (
    <LoadState
      loading={reports.isPending}
      error={reports.error}
      onRetry={() => void reports.refetch()}
    >
      <div className="cr-split">
        <ReportTree
          label="Power BI reports"
          groups={items.length ? [{ id: "power-bi", label: "Power BI", items }] : []}
          selected={selected}
          onSelect={(id) => {
            setEmbed(null);
            setSelected(id);
          }}
          empty={
            reports.data && !reports.data.set_up
              ? "Power BI is not set up."
              : "No report found."
          }
        />
        <div className="cr-viewer">
          <Panel title={chosen ? chosen.label : "Power BI Report"}>
            {reports.data && !reports.data.set_up ? (
              <p className="cr-nodata" role="status">
                Power BI is not set up. Staff connect your organization&apos;s Power BI
                workspace.
              </p>
            ) : selected ? (
              open.isPending && !embed ? (
                <NoData text="Opening the report..." />
              ) : embed ? (
                <BiFrame key={embed.report_id} embed={embed} />
              ) : (
                <NoData text={open.error ? messageOf(open.error) : PICK} />
              )
            ) : (
              <NoData text={PICK} />
            )}
          </Panel>
        </div>
      </div>
    </LoadState>
  );
}
