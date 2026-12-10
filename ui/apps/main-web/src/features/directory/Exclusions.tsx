import { type ReactNode, useEffect, useState } from "react";

import { messageOf } from "../../lib/api";
import { dateText } from "../records/format";
import { checkExclusions, fetchExclusions, reviewExclusion, type ExclusionCheck, type ExclusionStatus } from "./api";

type Tone = "good" | "accent" | "quiet";

const OUTCOMES: Record<ExclusionCheck["outcome"], [string, Tone]> = {
  no_match: ["No match", "good"],
  possible_match: ["Possible match, needs review", "accent"],
  not_checked: ["Not checked, needs review", "accent"],
  cleared: ["Cleared by review", "good"],
  confirmed: ["Confirmed on the list", "accent"],
};

function outcomeChip(check: ExclusionCheck) {
  const [text, tone] = OUTCOMES[check.outcome] ?? [check.outcome, "quiet" as Tone];
  return (
    <span className="ws-chip" data-tone={tone}>
      {text}
    </span>
  );
}

function matchText(entry: ExclusionCheck["matches"][number]) {
  const name = entry.organization || [entry.first_name, entry.last_name].filter(Boolean).join(" ");
  return [
    name,
    entry.npi ? `NPI ${entry.npi}` : "",
    entry.specialty,
    entry.state,
    entry.exclusion_type ? `type ${entry.exclusion_type}` : "",
    entry.excluded_on ? `excluded ${entry.excluded_on}` : "",
    entry.reinstated_on ? `reinstated ${entry.reinstated_on}` : "",
    entry.matched_by === "name" ? "matched by name only, may be someone else" : "matched by NPI",
  ]
    .filter(Boolean)
    .join(" · ");
}

/**
 * The doctor's screening against the public exclusion lists (the OIG's LEIE; SAM.gov needs
 * an account). A possible match or a failed lookup is for a person to review; the screen
 * never marks the doctor excluded on its own. Used by the doctor's record and by the old
 * Edit Doctor page, which passes its own button look.
 */
export function ExclusionPanel({
  tenantId,
  personId,
  hasNpi,
  canReview,
  buttonClass = "button button-secondary",
  primaryClass = "button",
  wrap = (body, actions) => (
    <section className="ad-card" aria-labelledby="exclusions-title">
      <div className="ad-card-head">
        <div>
          <h2 id="exclusions-title">Exclusion lists</h2>
          <p className="ad-muted">Screening against the OIG exclusion list. A match is for a person to review.</p>
        </div>
        <div className="ws-actions">{actions}</div>
      </div>
      <div className="ad-card-pad">{body}</div>
    </section>
  ),
}: {
  tenantId: string;
  personId: string;
  hasNpi: boolean;
  canReview: boolean;
  buttonClass?: string;
  primaryClass?: string;
  wrap?: (body: ReactNode, actions: ReactNode) => ReactNode;
}) {
  const [status, setStatus] = useState<ExclusionStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [decision, setDecision] = useState<"cleared" | "confirmed">("cleared");
  const [note, setNote] = useState("");
  const [noteError, setNoteError] = useState("");

  useEffect(() => {
    let current = true;
    setStatus(null);
    setError("");
    fetchExclusions(tenantId, personId)
      .then((found) => {
        if (current) setStatus(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenantId, personId]);

  const run = async (call: () => Promise<ExclusionStatus>) => {
    setBusy(true);
    setError("");
    try {
      setStatus(await call());
      return true;
    } catch (caught) {
      setError(messageOf(caught));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const latest = status?.latest ?? null;
  const history = status?.history ?? [];

  const review = async () => {
    if (!latest) return;
    if (!note.trim()) {
      setNoteError("Say why, such as a different state or birth year on the list.");
      return;
    }
    setNoteError("");
    if (await run(() => reviewExclusion(tenantId, latest.id, decision, note.trim()))) setNote("");
  };

  const actions = (
    <button type="button" className={buttonClass} disabled={busy || status === null} onClick={() => void run(() => checkExclusions(tenantId, personId))}>
      {busy ? "Checking..." : "Check exclusions"}
    </button>
  );

  const body = (
    <div className="ws-stack">
      {error ? (
        <p className="ws-muted" role="alert">
          {error}
        </p>
      ) : null}
      {status === null && !error ? <p className="ws-muted">Loading the exclusion checks...</p> : null}
      {status && !status.configured ? (
        <p className="ws-muted">No exclusion list is switched on yet. A check is kept as not checked for someone to review.</p>
      ) : null}
      {status && !latest ? <p className="ws-muted">Never screened.{hasNpi ? "" : " Add the NPI for a more exact check."}</p> : null}
      {latest ? (
        <dl className="ad-facts">
          <dt>Status</dt>
          <dd>{outcomeChip(latest)}</dd>
          <dt>List</dt>
          <dd>
            {latest.source_label}
            {latest.list_date ? ` (as of ${latest.list_date})` : ""}
          </dd>
          <dt>Checked</dt>
          <dd>{dateText(latest.checked_at)}</dd>
          <dt>Why</dt>
          <dd>{latest.reason || <span className="ws-muted">Not given</span>}</dd>
        </dl>
      ) : null}
      {latest && latest.matches.length > 0 ? (
        <ul className="ws-rows" aria-label="Entries on the list">
          {latest.matches.map((entry, index) => (
            <li key={`${entry.last_name}-${entry.npi}-${index}`}>{matchText(entry)}</li>
          ))}
        </ul>
      ) : null}
      {latest?.needs_review && canReview ? (
        <div className="ws-stack" role="group" aria-label="Review the check">
          <div className="ws-field">
            <label htmlFor={`exclusion-decision-${personId}`}>Decision</label>
            <select id={`exclusion-decision-${personId}`} className="ws-select" value={decision} onChange={(event) => setDecision(event.target.value as "cleared" | "confirmed")}>
              <option value="cleared">Cleared: not this doctor, or checked another way</option>
              <option value="confirmed">Confirmed: this doctor is on the list</option>
            </select>
          </div>
          <div className="ws-field">
            <label htmlFor={`exclusion-note-${personId}`}>Note</label>
            <textarea
              id={`exclusion-note-${personId}`}
              value={note}
              maxLength={1000}
              aria-invalid={noteError ? true : undefined}
              aria-describedby={noteError ? `exclusion-note-error-${personId}` : undefined}
              onChange={(event) => setNote(event.target.value)}
            />
            {noteError ? (
              <p id={`exclusion-note-error-${personId}`} className="ws-error">
                {noteError}
              </p>
            ) : null}
          </div>
          <div className="ws-actions">
            <button type="button" className={primaryClass} disabled={busy} onClick={() => void review()}>
              Save review
            </button>
          </div>
        </div>
      ) : null}
      {history.length > 1 ? (
        <details>
          <summary>Earlier checks ({history.length - 1})</summary>
          <ul className="ws-rows">
            {history.slice(1).map((check) => (
              <li key={check.id}>
                {dateText(check.checked_at)} · {check.source_label} · {OUTCOMES[check.outcome]?.[0] ?? check.outcome}
                {check.reason ? ` · ${check.reason}` : ""}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );

  return <>{wrap(body, actions)}</>;
}
