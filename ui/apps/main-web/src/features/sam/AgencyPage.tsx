import { useCallback, useEffect, useState } from "react";

import { messageOf } from "../../lib/api";
import { Loading } from "./parts";
import { addOrganizationUrl, fetchAgency, switchOrganization, type AgencyLine } from "./scaleApi";

/** Every client this browser is signed in to, one line each. Each line is read from that
 *  client's own organization with its own sign-in; nothing is mixed between them. */
export function AgencyPage() {
  const [items, setItems] = useState<AgencyLine[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(() => {
    setError("");
    fetchAgency()
      .then((found) => setItems(found.items))
      .catch((caught: unknown) => setError(messageOf(caught)));
  }, []);

  useEffect(() => {
    document.title = "Agency overview | Connect Answer";
    load();
  }, [load]);

  const open = async (line: AgencyLine) => {
    if (line.active) {
      window.location.assign("/app/sam");
      return;
    }
    setBusy(line.code);
    try {
      await switchOrganization(line.code);
      window.location.assign("/app/sam");
    } catch (caught) {
      setError(messageOf(caught));
      setBusy("");
    }
  };

  return (
    <div className="sam-page">
      <div className="ad-head">
        <div>
          <h1>Agency overview</h1>
          <p className="ad-sub">Each client you are signed in to on this browser</p>
        </div>
        <a className="button button-secondary" href={addOrganizationUrl("/app/agency")}>
          Sign in to another client
        </a>
      </div>
      {!items ? (
        <Loading what="The overview" error={error} onRetry={load} />
      ) : (
        <section className="ad-card ad-card-pad sam-card">
          {error ? (
            <p className="error" role="alert">
              {error}
            </p>
          ) : null}
          <table className="ws-table" aria-label="Clients">
            <thead>
              <tr>
                <th scope="col">Client</th>
                <th scope="col">Live campaigns</th>
                <th scope="col">Sent today</th>
                <th scope="col">Need a person</th>
                <th scope="col">Paused for deliverability</th>
                <th scope="col">
                  <span className="visually-hidden">Open</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((line) => (
                <tr key={line.code || line.name}>
                  <th scope="row">
                    {line.name}
                    {line.active ? <span className="ws-muted"> (open now)</span> : null}
                  </th>
                  {line.summary === null ? (
                    <td colSpan={4} className="ws-muted">
                      Could not be read just now.
                    </td>
                  ) : !line.summary.hired ? (
                    <td colSpan={4} className="ws-muted">
                      Sam is not set up here.
                    </td>
                  ) : (
                    <>
                      <td>{line.summary.live_campaigns}</td>
                      <td>{line.summary.sends_today}</td>
                      <td>{line.summary.needs_person}</td>
                      <td>
                        {line.summary.paused_by_deliverability ? (
                          <span className="ws-chip" data-tone="accent">
                            {line.summary.paused_by_deliverability}
                          </span>
                        ) : (
                          0
                        )}
                      </td>
                    </>
                  )}
                  <td>
                    <button
                      type="button"
                      className="ws-link"
                      disabled={busy !== ""}
                      onClick={() => void open(line)}
                    >
                      Open Sam<span className="visually-hidden"> for {line.name}</span>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="ws-muted">
            Only clients you signed in to on this browser are listed, each with its own sign-in. Signing out signs out
            of all of them.
          </p>
        </section>
      )}
    </div>
  );
}
