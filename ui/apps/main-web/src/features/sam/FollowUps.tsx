import { useCallback, useEffect, useState, type FormEvent } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import { deleteFollowUp, fetchFollowUps, saveFollowUp, type FollowUps as Steps } from "./api";
import { Loading } from "./parts";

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
  const [loadError, setLoadError] = useState("");
  const toast = useToast();

  const load = useCallback(() => {
    setLoadError("");
    fetchFollowUps(tenant.id)
      .then(setSteps)
      .catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [tenant.id]);

  useEffect(() => {
    load();
  }, [load]);

  /** Runs a save or a removal. What was typed stays in the form when it fails. */
  const act = async (work: () => Promise<Steps>, done: string, failed: string) => {
    setBusy(true);
    try {
      setSteps(await work());
      setAdding(false);
      toast.success(done);
    } catch (caught) {
      toast.error(`${failed} ${messageOf(caught)}`, { label: "Try again", run: () => void act(work, done, failed) });
    } finally {
      setBusy(false);
    }
  };

  const save = (touch: number, subject: string, body: string) =>
    act(() => saveFollowUp(tenant.id, touch, { subject, body }), `Email ${touch} saved.`, `Email ${touch} was not saved.`);

  if (!steps) return <Loading what="The follow-ups" error={loadError} onRetry={load} />;
  const next = steps.items.length + 2;
  const room = next <= steps.max_touches;

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="follow-title">
      <h2 id="follow-title">Follow-ups</h2>
      <p className="ws-muted">
        Sam sends these {gapDays} {gapDays === 1 ? "day" : "days"} apart, only to people who have
        not asked to stop. Use the same blanks as the first email. Change the gap in Settings.
      </p>
      {steps.items.length === 0 && !adding ? (
        <p className="ws-muted">No follow-ups yet. Sam sends only the first email.</p>
      ) : null}
      {steps.items.map((step) => (
        <Step
          key={`${step.touch}-${step.subject}-${step.body}`}
          draft={{ ...step, fresh: false }}
          gapDays={gapDays}
          busy={busy || !canManage}
          onSave={save}
          onRemove={(touch) =>
            act(
              () => deleteFollowUp(tenant.id, touch),
              `Email ${touch} and later ones removed.`,
              `Email ${touch} was not removed.`,
            )
          }
        />
      ))}
      {adding ? (
        <Step
          draft={{ touch: next, subject: "", body: "", fresh: true }}
          gapDays={gapDays}
          busy={busy || !canManage}
          onSave={save}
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
