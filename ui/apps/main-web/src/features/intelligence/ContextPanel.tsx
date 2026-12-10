import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../app/WorkspaceContext";
import { dateTimeText } from "../records/format";
import { useLoad, useSaver } from "../records/hooks";
import { Chip, Section } from "../records/kit";
import { percentText } from "./api";
import { fetchContext, LESSON_STATE_TEXT, refreshContext, type ScreenKey } from "./liveApi";
import { StatusChip } from "./parts";

/** Where a record reference opens, by its kind. Others are shown as text. */
const REF_LINKS: Record<string, (id: string) => string> = {
  order: (id) => `/app/orders/${id}`,
  billing_claim: (id) => `/app/billing/claims/${id}`,
  contact: (id) => `/app/contacts/${id}`,
  acquisition_lead: (id) => `/app/acquisition/leads/${id}`,
};

function RefLink({ value }: { value: string }) {
  const [kind = "", id = ""] = value.split(":", 2);
  const to = REF_LINKS[kind]?.(id);
  return to ? (
    <Link className="ad-link" to={to}>
      {kind.replace(/_/g, " ")}
    </Link>
  ) : (
    <span className="ws-muted">{kind.replace(/_/g, " ")}</span>
  );
}

/**
 * What Connect Intelligence knows about the record open on this screen: a few facts from
 * the record's own tables, the live suggestions about it and the lessons that apply. Record
 * references the reader may not open are left out and counted. A person may ask for the
 * screen's detectors to run again. Renders nothing while the reader may not see Connect
 * Intelligence; says so while it is switched off.
 */
export function ContextPanel({ screen, recordId, title = "Connect Intelligence" }: { screen: ScreenKey; recordId: string; title?: string }) {
  const { tenant } = useWorkspace();
  const state = useLoad(() => fetchContext(tenant.id, screen, recordId), [tenant.id, screen, recordId]);
  const saver = useSaver();
  const [note, setNote] = useState("");
  const context = state.data;
  if (!recordId || state.noAccess || (!context && !state.error)) return null;
  if (state.error) {
    return (
      <Section title={title}>
        <p className="ws-muted" role="status">
          Connect Intelligence could not be read just now.
        </p>
      </Section>
    );
  }
  if (!context) return null;
  const refresh = () =>
    saver.run(() => refreshContext(tenant.id, screen), "", {
      after: (answer) => {
        state.refresh();
        setNote(answer.ran.length ? "Checked again just now." : "The checks ran a few minutes ago. Try again later.");
      },
    });
  const empty = context.facts.length === 0 && context.suggestions.length === 0 && context.lessons.length === 0;
  return (
    <Section
      title={title}
      description={`Read ${dateTimeText(context.built_at)} from your own records. Nothing changes until a person decides.`}
      actions={
        <>
          {context.demo ? <Chip tone="accent">Demo data</Chip> : null}
          {context.stopped_by ? null : (
            <button type="button" className="ad-button" onClick={refresh} disabled={saver.busy}>
              Check again
            </button>
          )}
        </>
      }
    >
      {context.stopped_by ? (
        <p className="ws-muted" role="status">
          Connect Intelligence is switched off by {context.stopped_by}.
        </p>
      ) : empty ? (
        <p className="ws-muted">Nothing to point out about this record.</p>
      ) : (
        <div className="ws-stack">
          {context.facts.length ? (
            <ul className="ws-rows" aria-label="What the records say">
              {context.facts.map((fact) => (
                <li key={`${fact.kind}-${fact.label}`}>
                  <div className="ws-stack">
                    <span>
                      {fact.label}: <strong>{typeof fact.value === "number" ? fact.value.toLocaleString() : fact.value}</strong>
                    </span>
                    {fact.refs.length ? (
                      <span className="ws-muted">
                        {fact.refs.slice(0, 5).map((ref) => (
                          <RefLink key={ref} value={ref} />
                        ))}
                      </span>
                    ) : null}
                  </div>
                  {fact.severity === "warning" ? <Chip tone="accent">Check</Chip> : null}
                </li>
              ))}
            </ul>
          ) : null}
          {context.suggestions.length ? (
            <ul className="ws-rows" aria-label="Suggestions about this record">
              {context.suggestions.map((item) => (
                <li key={item.id}>
                  <div className="ws-stack">
                    <Link className="ad-link" to={`/app/intelligence/${item.id}`}>
                      {item.title}
                    </Link>
                    <span className="ws-muted">
                      {percentText(item.confidence)} confidence, {item.sample_size.toLocaleString()} records
                    </span>
                  </div>
                  <StatusChip status={item.status} label={item.status_label} />
                </li>
              ))}
            </ul>
          ) : null}
          {context.lessons.length ? (
            <ul className="ws-rows" aria-label="Lessons that apply">
              {context.lessons.map((lesson) => (
                <li key={lesson.id}>
                  <span>{lesson.label}</span>
                  <Chip tone="quiet">{LESSON_STATE_TEXT[lesson.state] ?? lesson.state}</Chip>
                </li>
              ))}
            </ul>
          ) : null}
          {context.hidden_refs ? (
            <p className="ws-muted">
              {context.hidden_refs.toLocaleString()} record link(s) left out: you do not have access to those records.
            </p>
          ) : null}
        </div>
      )}
      {note ? (
        <p className="ws-muted" role="status">
          {note}
        </p>
      ) : null}
    </Section>
  );
}
