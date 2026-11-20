import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  fetchThisWeek,
  fetchWeeklyReport,
  fetchWeeklyReports,
  saveSamSettings,
  type SamOverview,
  type WeeklyItem,
  type WeeklyReport,
} from "./api";
import { Problem, when } from "./parts";
import { kindLabel } from "./RepliesTab";

const day = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });

const statusText: Record<string, string> = {
  new: "Waiting for you",
  accepted: "Accepted",
  scheduled: "Meeting set",
  won: "Won",
  lost: "Lost",
  returned: "Sent back to Sam",
};

function Report({ report }: { report: WeeklyReport }) {
  const n = report.numbers;
  const stats: [string, number][] = [
    ["Sent", n.sent],
    ["Opened", n.opened],
    ["Clicked", n.clicked],
    ["Replies", n.replies],
    ["Hot leads", n.hot],
    ["New leads", n.new_leads],
  ];
  return (
    <div className="sam-report">
      <p className="sam-report-summary">{report.summary}</p>
      <div className="sam-stats sam-stats-small">
        {stats.map(([label, value]) => (
          <div key={label} className="sam-stat">
            <span>{label}</span>
            <strong>{value}</strong>
          </div>
        ))}
      </div>
      <p className="ws-muted">
        {n.first_emails} first emails and {n.follow_ups} follow-ups. {n.unsubscribed} unsubscribed,{" "}
        {n.bounced} bad addresses, {n.failed} failed. Your team replied {n.team_replies} times.
        {n.waiting ? ` ${n.waiting} hot leads are waiting for a reply.` : ""}
      </p>
      {report.emails.length > 0 ? (
        <div className="ws-table-wrap">
          <table className="ws-table">
            <thead>
              <tr>
                <th scope="col">Email</th>
                <th scope="col">Sent</th>
                <th scope="col">Opened</th>
                <th scope="col">Replied</th>
              </tr>
            </thead>
            <tbody>
              {report.emails.map((item) => (
                <tr key={item.name}>
                  <td>{item.name}</td>
                  <td>{item.sent}</td>
                  <td>{item.opened}</td>
                  <td>{item.replied}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {Object.keys(report.replies_by_kind).length > 0 ? (
        <p>
          <strong>Replies:</strong>{" "}
          {Object.entries(report.replies_by_kind)
            .map(([kind, count]) => `${kindLabel[kind] ?? kind} ${count}`)
            .join(" · ")}
        </p>
      ) : null}
      {report.hot.length > 0 ? (
        <div>
          <h3>Hot leads</h3>
          <ul className="sam-plain">
            {report.hot.map((item) => (
              <li key={`${item.name}-${item.status}`}>
                {item.name}
                {item.company ? ` (${item.company})` : ""}: {statusText[item.status] ?? item.status}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {report.suggestions.length > 0 ? (
        <div>
          <h3>Suggestions</h3>
          <ul className="sam-plain">
            {report.suggestions.map((tip) => (
              <li key={tip}>{tip}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

function WeeklyEmail({ sam, onSaved }: { sam: SamOverview; onSaved: (next: SamOverview) => void }) {
  const { tenant } = useWorkspace();
  const settings = sam.settings;
  const [on, setOn] = useState(settings?.weekly_report ?? true);
  const [to, setTo] = useState((settings?.report_emails ?? []).join(", "));
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  if (!settings) return null;

  const save = async () => {
    setBusy(true);
    try {
      onSaved(
        await saveSamSettings(tenant.id, {
          ...settings,
          weekly_report: on,
          report_emails: to.split(/[,;\s]+/).filter(Boolean),
        }),
      );
      toast.success(on ? "Weekly report email saved." : "The weekly report email is off.");
    } catch (caught) {
      toast.error(`The weekly report email was not saved. ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void save(),
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sam-weekly-email">
      <label className="sam-switch">
        <input
          type="checkbox"
          checked={on}
          disabled={!sam.can_manage}
          onChange={(event) => setOn(event.target.checked)}
        />
        <span>
          <strong>Email the report every Monday morning</strong>
          <span className="ws-muted"> From Connect Answer, to the addresses below.</span>
        </span>
      </label>
      <div className="ws-search">
        <input
          aria-label="Who gets the weekly report"
          placeholder="owner@yourbusiness.com, manager@yourbusiness.com"
          value={to}
          disabled={!sam.can_manage}
          onChange={(event) => setTo(event.target.value)}
        />
        {sam.can_manage ? (
          <button type="button" className="button button-secondary" disabled={busy} onClick={() => void save()}>
            {busy ? "Saving..." : "Save"}
          </button>
        ) : null}
      </div>
    </div>
  );
}

/** Weekly reports Sam writes every Monday, kept here, and the week so far. */
export function WeeklyReports({
  sam,
  onSaved,
}: {
  sam: SamOverview;
  onSaved: (next: SamOverview) => void;
}) {
  const { tenant } = useWorkspace();
  const [items, setItems] = useState<WeeklyItem[]>([]);
  // "" shows the week so far; otherwise a kept report.
  const [chosen, setChosen] = useState("");
  const [report, setReport] = useState<WeeklyReport | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setItems(await fetchWeeklyReports(tenant.id));
    } catch (caught) {
      setError(messageOf(caught));
    }
  }, [tenant.id]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    let current = true;
    setReport(null);
    (chosen ? fetchWeeklyReport(tenant.id, chosen) : fetchThisWeek(tenant.id))
      .then((found) => {
        if (current) setReport(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, chosen]);

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="weekly-title">
      <div className="sam-list-head">
        <h2 id="weekly-title">Weekly reports</h2>
        <select
          aria-label="Which week"
          className="ws-select"
          value={chosen}
          onChange={(event) => setChosen(event.target.value)}
        >
          <option value="">This week so far</option>
          {items.map((item) => (
            <option key={item.id} value={item.id}>
              Week of {day(item.period_start)}: {item.sent} sent, {item.replies} replies
            </option>
          ))}
        </select>
      </div>
      <Problem text={error} />
      {report ? (
        <>
          <p className="ws-muted">
            {day(report.period_start)} to {day(report.period_end)}
            {report.id ? "" : " (so far; the full report is written on Monday)"}
            {report.emailed_at ? ` · Emailed ${when(report.emailed_at)}` : ""}
          </p>
          <Report report={report} />
        </>
      ) : (
        <p className="ws-muted">Loading...</p>
      )}
      <WeeklyEmail key={(sam.settings?.report_emails ?? []).join(",")} sam={sam} onSaved={onSaved} />
    </section>
  );
}
