import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import { fileContent } from "./api";
import {
  applyMergeFields,
  approveCheckpoint,
  fetchCampaign,
  fetchCampaignToday,
  fetchCampaigns,
  launchCampaign,
  pauseCampaign,
  resumeCampaign,
  runIntake,
  simulateCampaign,
  updateCampaign,
  type Campaign,
  type CampaignDetail,
  type CampaignStep,
  type CampaignToday,
  type IntakeResult,
  type Simulation,
} from "./campaignsApi";
import { CampaignMailbox, ExperimentsCard } from "./CampaignScale";
import { AutonomyPanel, StrategyNote, WhatWeNoticed } from "./Conversations";
import { ImportsView } from "./ImportsView";
import { Loading, Notice } from "./parts";

const stateText: Record<Campaign["state"], string> = {
  draft: "Waiting for approval",
  approved: "Ready to launch",
  live: "Running",
  paused: "Paused",
  completed: "Finished",
};
const stateTone: Record<Campaign["state"], string> = {
  draft: "quiet",
  approved: "accent",
  live: "good",
  paused: "quiet",
  completed: "quiet",
};
const purposeText: Record<string, string> = {
  sales: "Sales",
  partnership: "Partnership",
  recruiting: "Recruiting or advisory",
  reengagement: "Re-engagement",
};
const checkpointText = { audience: "Audience", message: "Message", schedule: "Schedule" } as const;
const weekday = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** "Mon 7 Dec" from "2026-12-07". */
function dayLabel(value: string): string {
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1));
  const name = weekday[(date.getUTCDay() + 6) % 7];
  return `${name} ${date.getUTCDate()} ${date.toLocaleString("en", { month: "short", timeZone: "UTC" })}`;
}

/** A row of days, each with how many emails it carries. */
export function CalendarStrip({ simulation, label }: { simulation: Simulation; label: string }) {
  const highest = Math.max(1, ...simulation.days.map((day) => day.total));
  return (
    <figure className="sam-strip" aria-label={label}>
      <ol>
        {simulation.days.map((day) => (
          <li
            key={day.day}
            data-off={day.sending_day ? undefined : "true"}
            title={`${dayLabel(day.day)}: ${day.first} first, ${day.follow_up} follow-up`}
          >
            <span className="sam-strip-bar" style={{ height: `${Math.round((day.total / highest) * 100)}%` }} />
            <strong>{day.total}</strong>
            <small>{dayLabel(day.day).split(" ").slice(0, 2).join(" ")}</small>
          </li>
        ))}
      </ol>
      <figcaption className="ws-muted">
        Busiest day: {simulation.peak} {simulation.peak === 1 ? "email" : "emails"}
        {simulation.peak_day ? ` on ${dayLabel(simulation.peak_day)}` : ""}. {plural(simulation.total, "email", "emails")}{" "}
        in all.
        {simulation.not_started ? ` ${plural(simulation.not_started, "contact has", "contacts have")} not started by the end.` : ""}
      </figcaption>
      {simulation.notes.map((note) => (
        <p key={note} className="ws-muted">
          {note}
        </p>
      ))}
    </figure>
  );
}

/** The start box: what the person wants, and their files. */
function Start({ onPlanned }: { onPlanned: (result: IntakeResult, files: { filename: string; content: string }[], goal: string, text: string) => void }) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [goal, setGoal] = useState("");
  const [text, setText] = useState("");
  const [files, setFiles] = useState<{ filename: string; content: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);

  const add = async (picked: FileList | null) => {
    if (!picked) return;
    const next = [...files];
    for (const file of Array.from(picked)) {
      if (file.size > 5_000_000) {
        toast.error(`${file.name} is larger than 5 MB. Split it into smaller files.`);
        continue;
      }
      next.push({ filename: file.name, content: await fileContent(file) });
    }
    setFiles(next.slice(0, 10));
  };

  const read = async () => {
    setBusy(true);
    try {
      const result = await runIntake(tenant.id, { files, text, goal, answers: {}, save: false });
      onPlanned(result, files, goal, text);
    } catch (caught) {
      toast.error(`Sam couldn't read these. ${messageOf(caught)}`, { label: "Try again", run: () => void read() });
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-start-title">
      <h2 id="camp-start-title">What do you want to do?</h2>
      <div className="ws-field">
        <label htmlFor="camp-goal">In your words</label>
        <textarea
          id="camp-goal"
          rows={2}
          value={goal}
          placeholder="For example: email the hospitals on my list with my four emails, five new people a day."
          onChange={(event) => setGoal(event.target.value)}
        />
      </div>
      <div
        className="sam-drop"
        data-over={over ? "true" : undefined}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          void add(event.dataTransfer.files);
        }}
      >
        <p>Drop your files here: a contact list, your emails (Word or PDF), and any instructions.</p>
        <label className="button button-secondary sam-file">
          Choose files
          <input
            type="file"
            multiple
            className="visually-hidden"
            aria-label="Choose files"
            onChange={(event) => {
              void add(event.target.files);
              event.target.value = "";
            }}
          />
        </label>
        {files.length ? (
          <ul className="ws-list" aria-label="Files to read">
            {files.map((file) => (
              <li key={file.filename}>
                {file.filename}{" "}
                <button
                  type="button"
                  className="ws-link"
                  onClick={() => setFiles(files.filter((item) => item.filename !== file.filename))}
                >
                  Remove<span className="visually-hidden"> {file.filename}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
      <div className="ws-field">
        <label htmlFor="camp-paste">Or paste a list or an email</label>
        <textarea id="camp-paste" rows={3} value={text} onChange={(event) => setText(event.target.value)} />
      </div>
      <p className="ws-muted">Sam only reads them and proposes a plan. Nothing is sent until you approve and launch it.</p>
      <button
        type="button"
        className="button"
        disabled={busy || (!files.length && !text.trim() && !goal.trim())}
        onClick={() => void read()}
      >
        {busy ? "Reading..." : "Read and plan"}
      </button>
    </section>
  );
}

/** What Sam found, its questions, and the button that saves the plan. */
function Plan({
  result,
  onSave,
  onRefine,
  onCancel,
  busy,
}: {
  result: IntakeResult;
  onSave: (answers: Record<string, string>) => void;
  onRefine: (answers: Record<string, string>) => void;
  onCancel: () => void;
  busy: boolean;
}) {
  const [answers, setAnswers] = useState<Record<string, string>>(() =>
    Object.fromEntries(result.questions.map((item) => [item.key, item.suggestion])),
  );
  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-plan-title">
      <div className="sam-row-head">
        <h2 id="camp-plan-title">Sam&apos;s plan</h2>
        <button type="button" className="ws-link" onClick={onCancel}>
          Start over
        </button>
      </div>
      <p className="sam-says">{result.summary}</p>
      <StrategyNote strategy={result.strategy ?? ""} />
      {result.files.length ? (
        <p className="ws-muted">
          Read: {result.files.map((file) => `${file.name} (${file.kind})`).join(", ")}.
        </p>
      ) : null}
      {result.warnings.map((warning) => (
        <Notice key={warning}>{warning}</Notice>
      ))}
      <ul className="sam-plan">
        {result.campaigns.map((item) => (
          <li key={item.name}>
            <h3>
              {item.name}{" "}
              <span className="ws-chip" data-tone={item.hold_reason ? "quiet" : "good"}>
                {item.hold_reason ? "Held" : "Ready for review"}
              </span>
            </h3>
            <p>
              {purposeText[item.purpose] ?? item.purpose}. {plural(item.contacts, "contact", "contacts")}:{" "}
              {item.eligible} can start, {item.held} held.
              {item.emails.length
                ? ` ${plural(item.emails.length, "email", "emails")} from ${item.emails[0]?.source_document ?? "your file"}, ${item.delay} ${item.delay_unit === "calendar" ? "days" : "business days"} apart.`
                : " No emails yet."}
            </p>
            {item.value ? (
              <p>
                <strong>What they get:</strong> {item.value}{" "}
                {item.steps ? (
                  <span className="ws-chip" data-tone="quiet">
                    Sam drafts {plural(item.steps, "email", "emails")} (AI-written)
                  </span>
                ) : null}
              </p>
            ) : null}
            {item.hold_reason ? <p className="ws-muted">{item.hold_reason}</p> : null}
            {item.held_reasons.length ? (
              <ul className="ws-list">
                {item.held_reasons.slice(0, 5).map((reason) => (
                  <li key={reason.reason}>
                    {reason.count} held: {reason.reason}
                  </li>
                ))}
              </ul>
            ) : null}
            {item.warnings.map((warning) => (
              <p key={warning} className="ws-muted">
                {warning}
              </p>
            ))}
          </li>
        ))}
      </ul>
      {result.questions.length ? (
        <fieldset className="sam-questions">
          <legend>Before Sam plans the schedule</legend>
          {result.questions.map((item) => (
            <div className="ws-field" key={item.key}>
              <label htmlFor={`camp-q-${item.key}`}>{item.text}</label>
              {item.key === "contacts" ? (
                <textarea
                  id={`camp-q-${item.key}`}
                  rows={4}
                  value={answers[item.key] ?? ""}
                  onChange={(event) => setAnswers({ ...answers, [item.key]: event.target.value })}
                />
              ) : (
                <input
                  id={`camp-q-${item.key}`}
                  value={answers[item.key] ?? ""}
                  onChange={(event) => setAnswers({ ...answers, [item.key]: event.target.value })}
                />
              )}
            </div>
          ))}
          <button type="button" className="button button-secondary" disabled={busy} onClick={() => onRefine(answers)}>
            Update the plan
          </button>
        </fieldset>
      ) : null}
      <button
        type="button"
        className="button"
        disabled={busy || !result.campaigns.length}
        onClick={() => onSave(result.strategy ? { ...answers, strategy: result.strategy } : answers)}
      >
        {busy ? "Saving..." : "Save the plan for review"}
      </button>
      <p className="ws-muted">Saving makes draft campaigns. Nothing is sent until you approve and launch one.</p>
    </section>
  );
}

/** Whether follow-ups go as replies under the first email. For locked copy it is off by
 *  default, and switching it on says plainly that the follow-ups' subjects change. */
function ThreadSwitch({
  campaign,
  firstSubject,
  canChange,
  busy,
  onChange,
}: {
  campaign: Campaign;
  firstSubject: string;
  canChange: boolean;
  busy: boolean;
  onChange: (on: boolean) => void;
}) {
  const on = campaign.thread_follow_ups ?? false;
  const locked = campaign.content_mode === "exact";
  return (
    <div className="sam-thread">
      <label className="sam-switch">
        <input type="checkbox" checked={on} disabled={!canChange || busy} onChange={(event) => onChange(event.target.checked)} />
        <span>
          <strong>Send follow-ups as replies under the first email</strong>
        </span>
      </label>
      {locked ? (
        <p className={on ? "ws-notice" : "ws-muted"} role={on ? "status" : undefined}>
          {on
            ? `Your emails are locked copy. With this on, every follow-up's subject becomes "Re: ${firstSubject}" instead of the subject you wrote. The text of each email is still sent exactly as written.`
            : `Off: each email goes with the subject you wrote. Switching it on changes every follow-up's subject to "Re: ${firstSubject}".`}
        </p>
      ) : (
        <p className="ws-muted">
          {on
            ? `Follow-ups go under the first email with the subject "Re: ${firstSubject}".`
            : "Each follow-up goes as a new email with its own subject."}
        </p>
      )}
    </div>
  );
}

function EmailCard({
  step,
  canChange,
  onMerge,
}: {
  step: CampaignStep;
  canChange: boolean;
  onMerge: (position: number) => void;
}) {
  const [merged, setMerged] = useState(false);
  const hasBlanks = step.placeholders.length > 0;
  return (
    <article className="sam-email" aria-label={`Email ${step.position}`}>
      <header>
        <h4>
          Email {step.position}
          {step.position > 1 ? (
            <span className="ws-muted">
              {" "}
              · {step.delay} {step.unit === "calendar" ? "days" : "business days"} after the one before
            </span>
          ) : null}
        </h4>
        <span>
          {step.locked ? <span className="ws-chip">Exact copy</span> : null}{" "}
          {step.ai_written ? (
            <span className="ws-chip" data-tone="accent">
              Written by Sam
            </span>
          ) : null}{" "}
          {step.expired ? (
            <span className="ws-chip" data-tone="quiet">
              Out of date
            </span>
          ) : null}
        </span>
      </header>
      {hasBlanks ? (
        <div className="sam-row-head">
          <p className="ws-muted">
            Has blanks like {step.placeholders[0]}. Sam can fill them in for each person.
          </p>
          <div role="group" aria-label={`Email ${step.position} version`}>
            <button type="button" className="ws-link" aria-pressed={!merged} onClick={() => setMerged(false)}>
              Original
            </button>{" "}
            <button type="button" className="ws-link" aria-pressed={merged} onClick={() => setMerged(true)}>
              With merge fields
            </button>
          </div>
        </div>
      ) : null}
      <p>
        <strong>Subject:</strong> {merged ? step.merged_subject : step.subject}
      </p>
      <pre className="sam-copy">{merged ? step.merged_body : step.body}</pre>
      {step.valid_until ? <p className="ws-muted">Valid until {step.valid_until}.</p> : null}
      {step.source_document ? <p className="ws-muted">From {step.source_document}.</p> : null}
      {hasBlanks && canChange ? (
        <button type="button" className="button button-secondary" onClick={() => onMerge(step.position)}>
          Use merge fields in email {step.position}
        </button>
      ) : null}
    </article>
  );
}

/** The review page: Audience, Message and Schedule, then Launch. */
function Review({
  campaignId,
  canManage,
  onBack,
}: {
  campaignId: string;
  canManage: boolean;
  onBack: () => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [detail, setDetail] = useState<CampaignDetail | null>(null);
  const [simulation, setSimulation] = useState<Simulation | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [whatIf, setWhatIf] = useState("");

  const load = useCallback(async () => {
    const found = await fetchCampaign(tenant.id, campaignId);
    setDetail(found);
    if (!found.campaign.is_default) setSimulation(await simulateCampaign(tenant.id, campaignId, 30));
  }, [tenant.id, campaignId]);

  const retry = useCallback(() => {
    setError("");
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  useEffect(() => {
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  const act = async (name: string, run: () => Promise<CampaignDetail>, done: string) => {
    setBusy(name);
    try {
      setDetail(await run());
      toast.success(done);
      setSimulation(await simulateCampaign(tenant.id, campaignId, 30));
    } catch (caught) {
      toast.error(`${messageOf(caught)}`, { label: "Try again", run: () => void act(name, run, done) });
    } finally {
      setBusy("");
    }
  };

  const tryWhatIf = async (value: string) => {
    setWhatIf(value);
    const [enrolment, step] = value.split("|");
    try {
      setSimulation(
        await simulateCampaign(
          tenant.id,
          campaignId,
          30,
          enrolment && step ? [{ enrolment_id: enrolment, after_step: Number(step) }] : [],
        ),
      );
    } catch (caught) {
      toast.error(`The preview didn't update. ${messageOf(caught)}`);
    }
  };

  if (!detail) return <Loading what="The campaign" error={error} onRetry={retry} />;
  const { campaign } = detail;
  if (campaign.is_default) {
    return (
      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-default-title">
        <div className="sam-row-head">
          <h2 id="camp-default-title">Default campaign</h2>
          <button type="button" className="ws-link" onClick={onBack}>
            Back to campaigns
          </button>
        </div>
        <p className="ws-muted">
          This is how Sam works today: your Email tab&apos;s emails, your Settings, started and paused on the Send tab.
          Nothing about it changes here.
        </p>
        <ol className="sam-todo">
          {detail.default_steps.map((step) => (
            <li key={step.step}>
              {step.subject || "(no subject yet)"}
              {step.step > 1 ? ` · ${step.days_after} days after the one before` : ""}
            </li>
          ))}
        </ol>
      </section>
    );
  }
  const green = Object.fromEntries(detail.checkpoints.map((item) => [item.checkpoint, item.approved]));
  const ready = campaign.counts.eligible ?? 0;
  const approved = (campaign.counts.approved ?? 0) + ready;
  const held = (campaign.counts.held ?? 0) + (campaign.counts.stopped ?? 0);
  const editable = campaign.state === "draft" || campaign.state === "approved" || campaign.state === "paused";

  const approveButton = (checkpoint: keyof typeof checkpointText) =>
    canManage && editable ? (
      <button
        type="button"
        className={green[checkpoint] ? "button button-secondary" : "button"}
        disabled={busy !== ""}
        onClick={() =>
          void act(
            checkpoint,
            () => approveCheckpoint(tenant.id, campaign.id, checkpoint),
            `${checkpointText[checkpoint]} approved.`,
          )
        }
      >
        {green[checkpoint] ? `Approve ${checkpointText[checkpoint]} again` : `Approve ${checkpointText[checkpoint]}`}
      </button>
    ) : null;

  const mark = (checkpoint: keyof typeof checkpointText) => (
    <span className="ws-chip" data-tone={green[checkpoint] ? "good" : "quiet"}>
      {green[checkpoint] ? "Approved" : "Not approved yet"}
    </span>
  );

  return (
    <div className="sam-review">
      <div className="sam-row-head">
        <h2>
          {campaign.name}{" "}
          <span className="ws-chip" data-tone={stateTone[campaign.state]}>
            {stateText[campaign.state]}
          </span>
        </h2>
        <button type="button" className="ws-link" onClick={onBack}>
          Back to campaigns
        </button>
      </div>
      {campaign.hold_reason ? <Notice>{campaign.hold_reason}</Notice> : null}
      {detail.warnings.map((warning) => (
        <Notice key={warning}>{warning}</Notice>
      ))}

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-audience-title">
        <div className="sam-row-head">
          <h3 id="camp-audience-title">1. Audience {mark("audience")}</h3>
          {approveButton("audience")}
        </div>
        <p>
          {purposeText[campaign.purpose] ?? campaign.purpose}. {campaign.audience_rule || "Contacts you added."}{" "}
          {plural(approved, "person", "people")} can start; {held} held. At most {campaign.policy.org_limit} per
          organization; addresses at least &ldquo;{campaign.policy.minimum_certainty}&rdquo;.
        </p>
        {detail.held_reasons.length ? (
          <>
            <h4>Why people are held</h4>
            <ul className="ws-list" aria-label="Why people are held">
              {detail.held_reasons.map((item) => (
                <li key={item.reason}>
                  <strong>{item.count}</strong> {item.reason}
                </li>
              ))}
            </ul>
          </>
        ) : null}
      </section>

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-message-title">
        <div className="sam-row-head">
          <h3 id="camp-message-title">2. Message {mark("message")}</h3>
          {approveButton("message")}
        </div>
        <p className="ws-muted">
          These are the exact words each person gets. Sam adds only your postal address and the unsubscribe line below
          them.
        </p>
        {detail.steps.length > 1 ? (
          <ThreadSwitch
            campaign={campaign}
            firstSubject={detail.steps[0]?.subject ?? ""}
            canChange={canManage && (campaign.state === "draft" || campaign.state === "approved")}
            busy={busy === "thread"}
            onChange={(on) =>
              void act(
                "thread",
                () => updateCampaign(tenant.id, campaign.id, { thread_follow_ups: on }),
                on
                  ? "Follow-ups will go as replies under the first email. Approve the Message checkpoint again."
                  : "Each follow-up keeps its own subject. Approve the Message checkpoint again.",
              )
            }
          />
        ) : null}
        {detail.steps.length ? (
          detail.steps.map((step) => (
            <EmailCard
              key={step.position}
              step={step}
              canChange={canManage && editable}
              onMerge={(position) =>
                void act(
                  "merge",
                  () => applyMergeFields(tenant.id, campaign.id, position),
                  `Email ${position} now fills in each person's details.`,
                )
              }
            />
          ))
        ) : (
          <p>No emails yet.</p>
        )}
        {detail.steps.length ? (
          <ExperimentsCard
            campaign={campaign}
            steps={detail.steps}
            canChange={canManage}
            onChanged={() => void load().catch(() => undefined)}
          />
        ) : null}
      </section>

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-schedule-title">
        <div className="sam-row-head">
          <h3 id="camp-schedule-title">3. Schedule {mark("schedule")}</h3>
          {approveButton("schedule")}
        </div>
        <CampaignMailbox
          campaign={campaign}
          canChange={canManage && campaign.state !== "completed"}
          onChanged={() => void load().catch(() => undefined)}
        />
        <p>
          {campaign.policy.new_per_day} new {campaign.policy.new_per_day === 1 ? "person" : "people"} a day, at most{" "}
          {campaign.policy.total_per_day} emails a day, on{" "}
          {campaign.policy.send_days.map((day) => weekday[day]).join(", ")}. After the last email Sam waits{" "}
          {campaign.closure_wait} {campaign.closure_unit === "calendar" ? "days" : "business days"} for a reply. A reply
          stops the emails to that person.
        </p>
        {simulation ? <CalendarStrip simulation={simulation} label="Emails per day for the next 30 days" /> : null}
        {simulation && simulation.timelines.length ? (
          <>
            <div className="ws-field">
              <label htmlFor="camp-whatif">What if someone replies?</label>
              <select
                id="camp-whatif"
                className="ws-select"
                value={whatIf}
                onChange={(event) => void tryWhatIf(event.target.value)}
              >
                <option value="">Nobody replies</option>
                {simulation.timelines.slice(0, 20).flatMap((item) =>
                  item.sends.map((send) => (
                    <option key={`${item.enrolment_id}|${send.step}`} value={`${item.enrolment_id}|${send.step}`}>
                      {item.name || item.email} replies after email {send.step}
                    </option>
                  )),
                )}
              </select>
            </div>
            <table className="ws-table" aria-label="Each person's emails">
              <thead>
                <tr>
                  <th scope="col">Person</th>
                  <th scope="col">Emails</th>
                  <th scope="col">Ends</th>
                </tr>
              </thead>
              <tbody>
                {simulation.timelines.slice(0, 20).map((item) => (
                  <tr key={item.enrolment_id}>
                    <td>{item.name || item.email}</td>
                    <td>{item.sends.map((send) => `${send.step}: ${dayLabel(send.day)}`).join(" · ") || "Not yet"}</td>
                    <td>
                      {item.outcome === "replied"
                        ? "Replied"
                        : item.outcome === "completed_no_reply"
                          ? "No reply"
                          : "Still going"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : null}
      </section>

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-launch-title">
        <h3 id="camp-launch-title">Launch</h3>
        {campaign.state === "live" || campaign.state === "paused" ? (
          <p>This campaign has started. Open it from the campaign list to see today and pause it.</p>
        ) : detail.launch_gaps.length ? (
          <>
            <p>Before you can launch:</p>
            <ul className="sam-todo" aria-label="Still missing">
              {detail.launch_gaps.map((gap) => (
                <li key={gap}>{gap}</li>
              ))}
            </ul>
          </>
        ) : (
          <p>Everything is approved. Sam starts on the next sending day inside your sending hours.</p>
        )}
        {campaign.state === "draft" || campaign.state === "approved" ? (
          <button
            type="button"
            className="button"
            disabled={!canManage || detail.launch_gaps.length > 0 || busy !== ""}
            onClick={() => void act("launch", () => launchCampaign(tenant.id, campaign.id), "Launched. Sam has started.")}
          >
            Launch
          </button>
        ) : null}
        {!canManage ? <p className="ws-muted">Only an owner or administrator can launch.</p> : null}
      </section>
    </div>
  );
}

/** The campaign page after launch: today, the next 7 days, replies, held people. */
function Running({ campaignId, canManage, onBack, onReview }: { campaignId: string; canManage: boolean; onBack: () => void; onReview: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [today, setToday] = useState<CampaignToday | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => setToday(await fetchCampaignToday(tenant.id, campaignId)), [tenant.id, campaignId]);
  const retry = useCallback(() => {
    setError("");
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);
  useEffect(() => {
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  const toggle = async (live: boolean) => {
    setBusy(true);
    try {
      await (live ? pauseCampaign(tenant.id, campaignId) : resumeCampaign(tenant.id, campaignId));
      toast.success(
        live
          ? "Paused. Nothing more goes out until you resume."
          : "Resumed. Anything that fell due is spread over the next sending days.",
      );
      await load();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  if (!today) return <Loading what="The campaign" error={error} onRetry={retry} />;
  const { campaign } = today;
  const live = campaign.state === "live";
  return (
    <div className="sam-review">
      <div className="sam-row-head">
        <h2>
          {campaign.name}{" "}
          <span className="ws-chip" data-tone={stateTone[campaign.state]}>
            {stateText[campaign.state]}
          </span>
        </h2>
        <span>
          <button type="button" className="ws-link" onClick={onReview}>
            Review
          </button>{" "}
          <button type="button" className="ws-link" onClick={onBack}>
            Back to campaigns
          </button>
        </span>
      </div>
      <div className="sam-stats">
        <div className="sam-stat">
          <span>Sent today</span>
          <strong>{today.sent_today}</strong>
          <small>{plural(today.first_today, "first email", "first emails")}</small>
        </div>
        <div className="sam-stat">
          <span>In the sequence</span>
          <strong>{(campaign.counts.in_sequence ?? 0) + (campaign.counts.scheduled ?? 0)}</strong>
        </div>
        <div className="sam-stat">
          <span>Replied</span>
          <strong>{campaign.counts.replied ?? 0}</strong>
        </div>
        <div className="sam-stat">
          <span>Finished with no reply</span>
          <strong>{campaign.counts.completed_no_reply ?? 0}</strong>
        </div>
      </div>
      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-week-title">
        <h3 id="camp-week-title">Next 7 days</h3>
        <CalendarStrip simulation={today.next_days} label="Emails per day for the next 7 days" />
      </section>
      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-replies-title">
        <h3 id="camp-replies-title">Replies needing you</h3>
        {today.replied.length ? (
          <ul className="ws-list">
            {today.replied.map((item) => (
              <li key={item.id}>
                {item.name || item.email} {item.company ? `(${item.company})` : ""} replied. Sam stopped emailing them.
              </li>
            ))}
          </ul>
        ) : (
          <p className="ws-muted">No replies yet. They also show on the Replies and Hot leads tabs.</p>
        )}
      </section>
      <WhatWeNoticed campaignId={campaignId} />
      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-held-title">
        <h3 id="camp-held-title">Held contacts</h3>
        {today.held.length ? (
          <table className="ws-table">
            <thead>
              <tr>
                <th scope="col">Person</th>
                <th scope="col">Why</th>
              </tr>
            </thead>
            <tbody>
              {today.held.map((item) => (
                <tr key={item.id}>
                  <td>{item.name || item.email}</td>
                  <td>{item.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="ws-muted">Nobody is held.</p>
        )}
      </section>
      {canManage && (live || campaign.state === "paused") ? (
        <button type="button" className={live ? "button button-secondary" : "button"} disabled={busy} onClick={() => void toggle(live)}>
          {live ? "Pause" : "Resume"}
        </button>
      ) : null}
    </div>
  );
}

type View =
  | { kind: "list" }
  | { kind: "plan"; result: IntakeResult; files: { filename: string; content: string }[]; goal: string; text: string }
  | { kind: "review"; id: string }
  | { kind: "running"; id: string }
  | { kind: "imports" };

export function CampaignsTab({ canManage }: { canManage: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [campaigns, setCampaigns] = useState<Campaign[] | null>(null);
  const [error, setError] = useState("");
  const [view, setView] = useState<View>({ kind: "list" });
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => setCampaigns(await fetchCampaigns(tenant.id)), [tenant.id]);
  const retry = useCallback(() => {
    setError("");
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);
  useEffect(() => {
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  const back = () => {
    setView({ kind: "list" });
    retry();
  };

  if (view.kind === "review")
    return <Review campaignId={view.id} canManage={canManage} onBack={back} />;
  if (view.kind === "imports")
    return (
      <ImportsView
        campaigns={(campaigns ?? [])
          .filter((item) => !item.is_default && ["draft", "approved", "paused"].includes(item.state))
          .map((item) => ({ id: item.id, name: item.name }))}
        onBack={back}
        onChanged={retry}
      />
    );
  if (view.kind === "running")
    return (
      <Running
        campaignId={view.id}
        canManage={canManage}
        onBack={back}
        onReview={() => setView({ kind: "review", id: view.id })}
      />
    );

  const refine = async (answers: Record<string, string>) => {
    if (view.kind !== "plan") return;
    setSaving(true);
    try {
      const result = await runIntake(tenant.id, {
        files: view.files,
        text: view.text,
        goal: view.goal,
        answers: view.result.strategy ? { ...answers, strategy: view.result.strategy } : answers,
        save: false,
      });
      setView({ ...view, result });
    } catch (caught) {
      toast.error(`Sam couldn't update the plan. ${messageOf(caught)}`);
    } finally {
      setSaving(false);
    }
  };

  const save = async (answers: Record<string, string>) => {
    if (view.kind !== "plan") return;
    setSaving(true);
    try {
      const saved = await runIntake(tenant.id, {
        files: view.files,
        text: view.text,
        goal: view.goal,
        answers,
        save: true,
      });
      toast.success(
        `Saved ${plural(saved.campaign_ids.length, "campaign", "campaigns")} for review. Nothing has been sent.`,
      );
      for (const note of saved.notes) toast.error(note);
      await load();
      const first = saved.campaign_ids[0];
      setView(first ? { kind: "review", id: first } : { kind: "list" });
    } catch (caught) {
      toast.error(`The plan was not saved. ${messageOf(caught)}`, { label: "Try again", run: () => void save(answers) });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="sam-review">
      {view.kind === "plan" ? (
        <Plan
          key={view.result.summary}
          result={view.result}
          busy={saving}
          onSave={(answers) => void save(answers)}
          onRefine={(answers) => void refine(answers)}
          onCancel={() => setView({ kind: "list" })}
        />
      ) : canManage ? (
        <Start onPlanned={(result, files, goal, text) => setView({ kind: "plan", result, files, goal, text })} />
      ) : null}

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-list-title">
        <div className="sam-row-head">
          <h2 id="camp-list-title">Campaigns</h2>
          <button type="button" className="button button-secondary" onClick={() => setView({ kind: "imports" })}>
            Imports
          </button>
        </div>
        {!campaigns ? (
          <Loading what="Campaigns" error={error} onRetry={retry} />
        ) : (
          <table className="ws-table">
            <thead>
              <tr>
                <th scope="col">Campaign</th>
                <th scope="col">State</th>
                <th scope="col">People</th>
                <th scope="col">
                  <span className="visually-hidden">Open</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {campaigns.map((item) => {
                const started = item.state === "live" || item.state === "paused" || item.state === "completed";
                const people = Object.values(item.counts).reduce((sum, value) => sum + value, 0);
                return (
                  <tr key={item.id}>
                    <td>
                      <strong>{item.name}</strong>
                      {item.is_default ? <span className="ws-muted"> · how Sam works today</span> : null}
                      {item.hold_reason ? <div className="ws-muted">{item.hold_reason}</div> : null}
                    </td>
                    <td>
                      <span className="ws-chip" data-tone={stateTone[item.state]}>
                        {item.is_default && item.state === "draft" ? "Not running" : stateText[item.state]}
                      </span>
                    </td>
                    <td>
                      {item.is_default
                        ? `${people} active ${people === 1 ? "lead" : "leads"}`
                        : `${people} (${item.counts.held ?? 0} held)`}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="button button-secondary"
                        onClick={() =>
                          setView(
                            started && !item.is_default
                              ? { kind: "running", id: item.id }
                              : { kind: "review", id: item.id },
                          )
                        }
                      >
                        {started && !item.is_default ? "Open" : "Review"}
                        <span className="visually-hidden">: {item.name}</span>
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>
      {campaigns && campaigns.some((item) => !item.is_default) ? <AutonomyPanel canManage={canManage} /> : null}
    </div>
  );
}
