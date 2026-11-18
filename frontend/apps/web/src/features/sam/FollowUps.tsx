import { useCallback, useEffect, useState, type FormEvent } from "react";

import { messageOf } from "../auth/api";
import { useWorkspace } from "../workspace/WorkspaceContext";
import { deleteFollowUp, fetchFollowUps, saveFollowUp, type FollowUps as Steps } from "./api";
import { Notice, Problem } from "./parts";

interface Draft {
  touch: number;
  subject: string;
  body: string;
  /** Not saved yet. */
  fresh: boolean;
}

function Step({
  draft,
  gapDays,
  onSave,
  onRemove,
  busy,
}: {
  draft: Draft;
  gapDays: number;
  onSave: (touch: number, subject: string, body: string) => Promise<void>;
  onRemove: (touch: number) => Promise<void>;
  busy: boolean;
}) {
  const [subject, setSubject] = useState(draft.subject);
  const [body, setBody] = useState(draft.body);
  const changed = draft.fresh || subject !== draft.subject || body !== draft.body;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void onSave(draft.touch, subject, body);
  };

  return (
    <form className="sam-step" onSubmit={submit} noValidate>
      <h3>
        Email {draft.touch}{" "}
        <span className="ws-muted">
          · {gapDays} {gapDays === 1 ? "day" : "days"} after the one before
        </span>
      </h3>
      <div className="ws-field">
        <label htmlFor={`fu-subject-${draft.touch}`}>Subject</label>
        <input
          id={`fu-subject-${draft.touch}`}
          value={subject}
          onChange={(event) => setSubject(event.target.value)}
        />
      </div>
      <div className="ws-field">
        <label htmlFor={`fu-body-${draft.touch}`}>Message</label>
        <textarea
          id={`fu-body-${draft.touch}`}
          rows={6}
          value={body}
          onChange={(event) => setBody(event.target.value)}
        />
      </div>
      <div className="ws-actions">
        <button
          type="submit"
          className="button"
          disabled={busy || !changed || !subject.trim() || !body.trim()}
        >
          Save email {draft.touch}
        </button>
        <button
          type="button"
          className="ws-link"
          disabled={busy}
          onClick={() => void onRemove(draft.touch)}
        >
          Remove
        </button>
      </div>
    </form>
  );
}

/** The emails after the first. Each goes out after the gap, to people who have not
 *  asked to stop. */
export function FollowUps({ gapDays, canManage }: { gapDays: number; canManage: boolean }) {
  const { tenant } = useWorkspace();
  const [steps, setSteps] = useState<Steps | null>(null);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setSteps(await fetchFollowUps(tenant.id));
    } catch (caught) {
      setError(messageOf(caught));
    }
  }, [tenant.id]);

  useEffect(() => {
    void load();
  }, [load]);

  const act = async (work: () => Promise<Steps>, done: string) => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      setSteps(await work());
      setAdding(false);
      setMessage(done);
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  if (!steps) return <Problem text={error} />;
  const next = steps.items.length + 2;
  const room = next <= steps.max_touches;

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="follow-title">
      <h2 id="follow-title">Follow-ups</h2>
      <p className="ws-muted">
        Sam sends these {gapDays} {gapDays === 1 ? "day" : "days"} apart, only to people who have
        not asked to stop. Use the same blanks as the first email. Change the gap in Settings.
      </p>
      {message ? <Notice>{message}</Notice> : null}
      <Problem text={error} />
      {steps.items.length === 0 && !adding ? (
        <p className="ws-muted">No follow-ups yet. Sam sends only the first email.</p>
      ) : null}
      {steps.items.map((step) => (
        <Step
          key={`${step.touch}-${step.subject}-${step.body}`}
          draft={{ ...step, fresh: false }}
          gapDays={gapDays}
          busy={busy || !canManage}
          onSave={(touch, subject, body) =>
            act(() => saveFollowUp(tenant.id, touch, { subject, body }), `Email ${touch} saved.`)
          }
          onRemove={(touch) =>
            act(() => deleteFollowUp(tenant.id, touch), `Email ${touch} and later ones removed.`)
          }
        />
      ))}
      {adding ? (
        <Step
          draft={{ touch: next, subject: "", body: "", fresh: true }}
          gapDays={gapDays}
          busy={busy || !canManage}
          onSave={(touch, subject, body) =>
            act(() => saveFollowUp(tenant.id, touch, { subject, body }), `Email ${touch} saved.`)
          }
          onRemove={() => {
            setAdding(false);
            return Promise.resolve();
          }}
        />
      ) : null}
      {canManage && room && !adding ? (
        <button
          type="button"
          className="button button-secondary"
          onClick={() => setAdding(true)}
        >
          Add follow-up {next - 1}
        </button>
      ) : null}
      {!canManage ? (
        <p className="ws-muted">Only an administrator can change the follow-ups.</p>
      ) : null}
    </section>
  );
}
