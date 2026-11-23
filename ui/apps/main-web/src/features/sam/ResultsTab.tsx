import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  csvUrl,
  fetchContacts,
  fetchToday,
  sendSummaryNow,
  type ContactRow,
  type Today,
} from "./api";
import { Loading, Problem, when } from "./parts";
import { kindLabel } from "./RepliesTab";

const PAGE = 25;

function Stat({ label, value, note }: { label: string; value: number; note?: string }) {
  return (
    <div className="sam-stat">
      <span>{label}</span>
      <strong>{value}</strong>
      {note ? <small>{note}</small> : null}
    </div>
  );
}

export function ResultsTab({ canManage }: { canManage: boolean }) {
  const { tenant } = useWorkspace();
  const [today, setToday] = useState<Today | null>(null);
  const [rows, setRows] = useState<ContactRow[]>([]);
  const [total, setTotal] = useState(0);
  const [query, setQuery] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [test, setTest] = useState(false);
  const [scanners, setScanners] = useState(false);
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const toast = useToast();

  const filters = { query, from, to, includeTest: test, includeScanners: scanners };

  const load = useCallback(async () => {
    setLoadError("");
    try {
      const [summary, list] = await Promise.all([
        fetchToday(tenant.id, scanners, test),
        fetchContacts(tenant.id, { query, from, to, includeTest: test, includeScanners: scanners }, PAGE, page * PAGE),
      ]);
      setToday(summary);
      setRows(list.items);
      setTotal(list.total);
    } catch (caught) {
      setLoadError(messageOf(caught));
    }
    // `attempt` makes "Try again" load once more with the same filters.
  }, [tenant.id, query, from, to, test, scanners, page, attempt]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    void load();
  }, [load]);

  const retry = () => setAttempt((count) => count + 1);

  const summary = async () => {
    setBusy(true);
    try {
      await sendSummaryNow(tenant.id);
      toast.success("The summary is on its way to your mailbox.");
    } catch (caught) {
      toast.error(`The summary was not sent. ${messageOf(caught)}`, { label: "Try again", run: () => void summary() });
    } finally {
      setBusy(false);
    }
  };

  if (!today) return <Loading what="Your results" error={loadError} onRetry={retry} />;
  const pages = Math.max(Math.ceil(total / PAGE), 1);

  return (
    <>
      {loadError ? (
        <div className="ad-card ad-card-pad sam-card">
          <Problem text={`The results didn't update. ${loadError}`} />
          <button type="button" className="button button-secondary" onClick={retry}>
            Try again
          </button>
        </div>
      ) : null}

      <div className="sam-stats">
        <Stat label="Sent today" value={today.sent} />
        <Stat label="Opened" value={today.opened} note="approximate" />
        <Stat label="Clicked" value={today.clicked} />
        <Stat label="Replies" value={today.replies} />
        <Stat label="New hot leads" value={today.hot} />
        <Stat label="Failed" value={today.failed} />
      </div>

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="results-title">
        <div className="sam-list-head">
          <h2 id="results-title">How it&apos;s going</h2>
          <div className="ws-actions">
            <a className="button button-secondary" href={csvUrl(tenant.id, filters)} download>
              Download spreadsheet
            </a>
            {canManage ? (
              <button
                type="button"
                className="button button-secondary"
                disabled={busy}
                onClick={() => void summary()}
              >
                {busy ? "Sending..." : "Email me a summary"}
              </button>
            ) : null}
          </div>
        </div>
        {today.opens_counted === false ? (
          <p className="ws-banner" role="status">
            <strong>Opens can&apos;t be counted on this server.</strong> It is only reachable from this
            computer, and mail apps such as Gmail and Outlook fetch the image that counts an open from
            their own servers. Clicks on links still count when you click them on this computer.
          </p>
        ) : null}
        <details className="sam-rules">
          <summary>How Sam counts opens, clicks and replies</summary>
          <ul className="sam-plain">
            <li>
              Opens are approximate. Some mail apps block the small image that counts an open, and some
              load it before anyone reads the email.
            </li>
            <li>
              An open or a click within 3 seconds of sending is counted as a mail scanner, not a person.
              So are visits from known scanners such as Microsoft Defender and Proofpoint. Scanners are
              left out unless you tick Include likely scanners.
            </li>
            <li>Clicks are counted for every web link in the email. A click on your booking link makes the lead hot.</li>
            <li>
              Replies are read from your mailbox every few minutes, or when you press Check now on the
              Replies tab.
            </li>
            <li>
              Test emails are counted too, but only shown when you tick Include test emails. They never
              count in the weekly report, and a reply to one never stops a lead or makes it hot.
            </li>
          </ul>
        </details>
        <div className="sam-filters">
          <div className="ws-field">
            <label htmlFor="res-q">Search</label>
            <input
              id="res-q"
              type="search"
              value={query}
              onChange={(event) => {
                setPage(0);
                setQuery(event.target.value);
              }}
            />
          </div>
          <div className="ws-field">
            <label htmlFor="res-from">Sent from</label>
            <input
              id="res-from"
              type="date"
              value={from}
              onChange={(event) => {
                setPage(0);
                setFrom(event.target.value);
              }}
            />
          </div>
          <div className="ws-field">
            <label htmlFor="res-to">Sent until</label>
            <input
              id="res-to"
              type="date"
              value={to}
              onChange={(event) => {
                setPage(0);
                setTo(event.target.value);
              }}
            />
          </div>
        </div>
        <div className="ws-actions">
          <label className="sam-switch">
            <input
              type="checkbox"
              checked={test}
              onChange={(event) => {
                setPage(0);
                setTest(event.target.checked);
              }}
            />
            Include test emails
          </label>
          <label className="sam-switch">
            <input
              type="checkbox"
              checked={scanners}
              onChange={(event) => {
                setPage(0);
                setScanners(event.target.checked);
              }}
            />
            Include likely scanners
          </label>
        </div>

        {rows.length === 0 ? (
          <p className="ws-muted">Nothing here yet. Results appear once Sam has sent emails.</p>
        ) : (
          <div className="ws-table-wrap">
            <table className="ws-table">
              <thead>
                <tr>
                  <th scope="col">Lead</th>
                  <th scope="col">Sent</th>
                  <th scope="col">Opened</th>
                  <th scope="col">Clicked</th>
                  <th scope="col">Replied</th>
                  <th scope="col">Meeting</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.lead_id}>
                    <td>
                      {row.name || row.email}
                      <p className="ws-muted">
                        {row.name ? `${row.email} · ` : ""}
                        {row.company}
                      </p>
                    </td>
                    <td>
                      {row.emails_sent}
                      {row.last_sent_at ? <p className="ws-muted">{when(row.last_sent_at)}</p> : null}
                    </td>
                    <td>{row.opens}</td>
                    <td>{row.clicks}</td>
                    <td>{row.reply ? (kindLabel[row.reply] ?? row.reply) : ""}</td>
                    <td>{row.converted ? "Yes" : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {total > PAGE ? (
          <div className="ws-actions">
            <button
              type="button"
              className="ws-link"
              disabled={page === 0}
              onClick={() => setPage(page - 1)}
            >
              Previous
            </button>
            <span className="ws-muted">
              Page {page + 1} of {pages}
            </span>
            <button
              type="button"
              className="ws-link"
              disabled={page + 1 >= pages}
              onClick={() => setPage(page + 1)}
            >
              Next
            </button>
          </div>
        ) : null}
      </section>
    </>
  );
}
