import { useCallback, useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { messageOf } from "../../lib/api";
import { EmployeeIcon } from "../employees/EmployeeIcon";
import { GuideLink } from "../employees/guides";
import { Field, useToast } from "@connect/ui-web";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  fetchSam,
  hireSam,
  saveSamSettings,
  type SamOverview,
  type SamSettings,
} from "./api";
import { BrainTab } from "./BrainTab";
import { CampaignsTab } from "./CampaignsTab";
import { EmailsTab } from "./EmailsTab";
import { HotLeadsTab } from "./HotLeadsTab";
import { LeadsTab } from "./LeadsTab";
import { BookingWebhookCard } from "./BookingWebhook";
import { DeliverabilityPanel, OtherMailboxes } from "./MailboxesPanel";
import { MailboxTab, returnedFrom, type Returned } from "./MailboxTab";
import { RepliesTab } from "./RepliesTab";
import { ResultsTab } from "./ResultsTab";
import { WeeklyReports } from "./WeeklyReports";
import { Loading } from "./parts";
import { SendTab } from "./SendTab";
import { ScreenNote } from "../records/kit";
import { samNotes } from "./notes";

type Tab =
  | "ready"
  | "brain"
  | "leads"
  | "email"
  | "mailbox"
  | "send"
  | "campaigns"
  | "replies"
  | "hot"
  | "results"
  | "settings";

const tabs: { key: Tab; label: string }[] = [
  { key: "ready", label: "Get ready" },
  { key: "brain", label: "Brain" },
  { key: "leads", label: "Leads" },
  { key: "email", label: "Email" },
  { key: "mailbox", label: "Mailboxes" },
  { key: "send", label: "Send" },
  { key: "campaigns", label: "Campaigns" },
  { key: "replies", label: "Replies" },
  { key: "hot", label: "Hot leads" },
  { key: "results", label: "Reports" },
  { key: "settings", label: "Settings" },
];

/** Which tab does the work for each step of the checklist. */
const stepTab: Record<string, Tab> = {
  business: "settings",
  leads: "leads",
  email: "email",
  mailbox: "mailbox",
};

const weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const defaultSendDays = [0, 1, 2, 3, 4];

const zoneLabel: Record<string, string> = {
  "America/New_York": "Eastern",
  "America/Chicago": "Central",
  "America/Denver": "Mountain",
  "America/Phoenix": "Arizona",
  "America/Los_Angeles": "Pacific",
  "America/Anchorage": "Alaska",
  "Pacific/Honolulu": "Hawaii",
  UTC: "UTC",
};

/** Sam is not paid for yet, or is waiting for an administrator to open it once. */
function Locked({ paid }: { paid: boolean }) {
  return (
    <section className="ad-card ad-card-pad sam-empty">
      <EmployeeIcon who="outbound_sales" />
      <h1>{paid ? "Sam is almost ready" : "Sam is not hired yet"}</h1>
      <p className="ad-muted">
        {paid
          ? "Ask an administrator of your organization to open Sam once. After that everyone on your team can use it."
          : "Sam writes to your leads by email and tells you who is interested. You can hire Sam on the AI employees page."}
      </p>
      <p>
        <GuideLink who="outbound_sales" name="Sam" />
      </p>
      {paid ? null : (
        <Link className="button" to="/app/employees">
          View AI employees
        </Link>
      )}
    </section>
  );
}

function Ready({ sam, go }: { sam: SamOverview; go: (tab: Tab) => void }) {
  const checklist = sam.checklist;
  if (!checklist) return null;
  const next = checklist.items.find((item) => item.state === "todo");
  return (
    <section className="ad-card" aria-labelledby="sam-ready-title">
      <div className="ad-card-head">
        <div>
          <h2 id="sam-ready-title">Get Sam ready</h2>
          <p className="ad-muted">
            {checklist.done} of {checklist.total} done.{" "}
            {checklist.ready
              ? "Everything is ready. Go to Send."
              : "Finish these steps, then send from the Send tab."}
          </p>
        </div>
      </div>
      <ol className="ws-check">
        {checklist.items.map((item, index) => (
          <li
            key={item.key}
            data-state={item.state}
            data-next={item.key === next?.key ? "true" : undefined}
          >
            <span className="ws-mark" aria-hidden="true">
              {item.state === "done" ? "✓" : index + 1}
            </span>
            <div>
              <h3>
                {item.title}
                {item.state === "done" ? (
                  <span className="ws-chip" data-tone="good">
                    Done
                  </span>
                ) : null}
              </h3>
              <p>{item.detail}</p>
            </div>
            <div className="ws-actions">
              {stepTab[item.key] ? (
                <button
                  type="button"
                  className={item.key === next?.key ? "button" : "button button-secondary"}
                  onClick={() => go(stepTab[item.key] ?? "ready")}
                >
                  {item.state === "done" ? "Edit" : item.key === next?.key ? "Start" : "Open"}
                  <span className="visually-hidden">: {item.title}</span>
                </button>
              ) : null}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function SettingsForm({ sam, onSaved }: { sam: SamOverview; onSaved: (next: SamOverview) => void }) {
  const { tenant } = useWorkspace();
  const [values, setValues] = useState<SamSettings | null>(sam.settings);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  if (!values) return null;
  const locked = !sam.can_manage;
  // Organizations saved before sending days existed send Monday to Friday.
  const sendDays = values.send_days ?? defaultSendDays;
  const noDays = sendDays.length === 0;
  const text = (name: keyof SamSettings) => (event: { target: { value: string } }) =>
    setValues((existing) => (existing ? { ...existing, [name]: event.target.value } : existing));
  const whole = (name: keyof SamSettings) => (event: { target: { value: string } }) =>
    setValues((existing) =>
      existing ? { ...existing, [name]: Number(event.target.value) || 0 } : existing,
    );

  const save = async () => {
    setBusy(true);
    try {
      const next = await saveSamSettings(tenant.id, { ...values, send_days: sendDays });
      setValues(next.settings);
      toast.success("Settings saved.");
      onSaved(next);
    } catch (caught) {
      // The form keeps what was typed.
      toast.error(`Settings were not saved. ${messageOf(caught)}`, { label: "Try again", run: () => void save() });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="sam-two"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
      noValidate
    >
      <div className="ad-card ad-card-pad sam-card">
        <h2>Your business</h2>
        <Field id="sam-business" label="Business name" value={values.business_name} onChange={text("business_name")} disabled={locked} />
        <div className="ws-field">
          <label htmlFor="sam-address">Mailing address</label>
          <textarea
            id="sam-address"
            rows={3}
            aria-describedby="sam-address-hint"
            value={values.mailing_address}
            onChange={text("mailing_address")}
            disabled={locked}
          />
          <p className="ws-hint" id="sam-address-hint">
            The law says every sales email must show a postal address.
          </p>
        </div>
        <Field id="sam-from" label="Emails come from (name)" value={values.from_name} onChange={text("from_name")} disabled={locked} />
        <Field id="sam-reply" label="Replies go to (email)" type="email" value={values.reply_to} onChange={text("reply_to")} disabled={locked} />
      </div>

      <div className="ad-card ad-card-pad sam-card">
        <h2>How Sam works</h2>
        <label className="sam-switch">
          <input
            type="checkbox"
            checked={values.test_mode}
            disabled={locked}
            onChange={(event) =>
              setValues((existing) =>
                existing ? { ...existing, test_mode: event.target.checked } : existing,
              )
            }
          />
          <span>
            <strong>Test mode</strong>
            <span className="ws-muted"> Emails go to you, not to leads.</span>
          </span>
        </label>
        <label className="sam-switch">
          <input
            type="checkbox"
            checked={values.track_opens}
            disabled={locked}
            onChange={(event) =>
              setValues((existing) =>
                existing ? { ...existing, track_opens: event.target.checked } : existing,
              )
            }
          />
          <span>
            <strong>Track opens and clicks</strong>
            <span className="ws-muted"> Adds a tiny image and wraps links so Results can count them.</span>
          </span>
        </label>
        <div className="ws-field">
          <label htmlFor="sam-summary">Summary email</label>
          <select
            id="sam-summary"
            className="ws-select"
            value={values.summary}
            disabled={locked}
            onChange={(event) =>
              setValues((existing) =>
                existing
                  ? { ...existing, summary: event.target.value as SamSettings["summary"] }
                  : existing,
              )
            }
          >
            <option value="off">Off</option>
            <option value="daily">Every day after work</option>
            <option value="weekly">Every Monday after work</option>
          </select>
          <p className="ws-hint">It goes to your connected mailbox.</p>
        </div>
        <Field id="sam-test" label="Send tests to (email)" type="email" value={values.test_address} onChange={text("test_address")} disabled={locked} />
        <div className="ws-row">
          <Field id="sam-cap" label="Emails per day" type="number" min={1} max={200} value={values.daily_cap} onChange={whole("daily_cap")} disabled={locked} />
          <Field id="sam-touches" label="Emails per lead" type="number" min={1} max={10} value={values.max_touches} onChange={whole("max_touches")} disabled={locked} />
          <Field id="sam-gap" label="Days between" type="number" min={1} max={30} value={values.follow_up_gap_days} onChange={whole("follow_up_gap_days")} disabled={locked} />
        </div>
        <div className="ws-row">
          <Field id="sam-start" label="Send from" type="time" value={values.window_start} onChange={text("window_start")} disabled={locked} />
          <Field id="sam-end" label="Send until" type="time" value={values.window_end} onChange={text("window_end")} disabled={locked} />
          <div className="ws-field">
            <label htmlFor="sam-zone">Time zone</label>
            <select id="sam-zone" className="ws-select" value={values.time_zone} onChange={text("time_zone")} disabled={locked}>
              {sam.time_zones.map((zone) => (
                <option key={zone} value={zone}>
                  {zoneLabel[zone] ?? zone}
                </option>
              ))}
            </select>
          </div>
        </div>
        <fieldset className="sam-days">
          <legend>Sending days</legend>
          {weekdays.map((label, day) => (
            <label key={label} className="sam-day">
              <input
                type="checkbox"
                disabled={locked}
                checked={sendDays.includes(day)}
                onChange={(event) =>
                  setValues((existing) =>
                    existing
                      ? {
                          ...existing,
                          send_days: (event.target.checked
                            ? [...sendDays.filter((item) => item !== day), day]
                            : sendDays.filter((item) => item !== day)
                          ).sort((a, b) => a - b),
                        }
                      : existing,
                  )
                }
              />
              {label}
            </label>
          ))}
          {noDays ? (
            <p className="ws-hint" role="alert">
              Choose at least one day Sam may send on.
            </p>
          ) : (
            <p className="ws-hint">Sam sends by itself only on these days.</p>
          )}
        </fieldset>
        {locked ? (
          <p className="ws-muted">Only an administrator can change these.</p>
        ) : (
          <button type="submit" className="button" disabled={busy || noDays}>
            {busy ? "Saving..." : "Save settings"}
          </button>
        )}
      </div>
    </form>
  );
}

export function SamPage() {
  const { tenant } = useWorkspace();
  const [sam, setSam] = useState<SamOverview | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("ready");
  const [returned, setReturned] = useState<Returned | null>(null);
  const location = useLocation();
  const navigate = useNavigate();

  const refresh = useCallback(() => {
    setError("");
    fetchSam(tenant.id)
      // Paying for Sam is the hire. The first administrator to open Sam after that
      // sets it up, with safe defaults, and lands on Get ready.
      .then((found) =>
        found.paid && !found.hired && found.can_manage ? hireSam(tenant.id, tenant.name) : found,
      )
      .then(setSam)
      .catch((caught: unknown) => setError(messageOf(caught)));
  }, [tenant.id, tenant.name]);

  useEffect(() => {
    setSam(null);
    setError("");
    setTab("ready");
    refresh();
  }, [refresh]);

  // Google or Microsoft sends the person back here with the result in the address. Show
  // it on the Mailbox tab, then tidy the address so a refresh does not show it again.
  useEffect(() => {
    const query = new URLSearchParams(location.search);
    const asked = query.get("tab");
    if (asked && tabs.some((item) => item.key === asked)) {
      setTab(asked as Tab);
      void navigate("/app/sam", { replace: true });
      return;
    }
    const result = query.get("mailbox");
    if (!result) return;
    setReturned(returnedFrom(result, query));
    setTab("mailbox");
    void navigate("/app/sam", { replace: true });
    refresh();
  }, [location.search, navigate, refresh]);

  const choose = (next: Tab) => {
    setReturned(null);
    setTab(next);
  };

  if (!sam) {
    return (
      <section className="panel">
        <h1>Sam</h1>
        <Loading what="Sam" error={error} onRetry={refresh} />
      </section>
    );
  }
  if (!sam.paid || !sam.hired) return <Locked paid={sam.paid} />;

  return (
    <div className="sam-page">
      <p className="ws-back">
        <Link to="/app/employees">← Back to AI employees</Link>
      </p>
      <div className="ad-head">
        <div className="sam-title">
          <EmployeeIcon who="outbound_sales" />
          <div>
            <h1>Sam</h1>
            <p className="ad-sub">
              Outbound Sales · AI employee · <Link to="/app/agency">Agency overview</Link> ·{" "}
              <GuideLink who="outbound_sales" name="Sam" />
            </p>
          </div>
        </div>
        <ul className="sam-facts">
          <li>
            <strong>{sam.active_leads}</strong> {sam.active_leads === 1 ? "lead" : "leads"}
          </li>
          <li>
            <span className="ws-chip" data-tone={sam.settings?.test_mode ? "accent" : "quiet"}>
              {sam.settings?.test_mode ? "Test mode on" : "Test mode off"}
            </span>
          </li>
          <li>
            <span className="ws-chip" data-tone={sam.checklist?.ready ? "good" : "quiet"}>
              {sam.checklist?.ready ? "Ready to send" : "Setup not finished"}
            </span>
          </li>
        </ul>
      </div>
      <ScreenNote book={samNotes} id="sam" />

      <div className="sam-tabs" role="group" aria-label="Sam's pages">
        {tabs.map((item) => (
          <button
            key={item.key}
            type="button"
            aria-pressed={tab === item.key}
            onClick={() => choose(item.key)}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === "ready" ? <Ready sam={sam} go={choose} /> : null}
      {tab === "leads" ? <LeadsTab onChanged={refresh} /> : null}
      {tab === "email" ? <EmailsTab sam={sam} onChanged={refresh} onSaved={setSam} /> : null}
      {tab === "mailbox" ? (
        <>
          <MailboxTab canManage={sam.can_manage} returned={returned} onChanged={refresh} />
          <OtherMailboxes canManage={sam.can_manage} onChanged={refresh} />
          <DeliverabilityPanel canManage={sam.can_manage} />
        </>
      ) : null}
      {tab === "send" ? (
        <SendTab canManage={sam.can_manage} go={choose} onChanged={refresh} />
      ) : null}
      {tab === "campaigns" ? <CampaignsTab canManage={sam.can_manage} /> : null}
      {tab === "replies" ? (
        <RepliesTab canManage={sam.can_manage} go={choose} onChanged={refresh} />
      ) : null}
      {tab === "brain" ? <BrainTab /> : null}
      {tab === "hot" ? <HotLeadsTab onChanged={refresh} sam={sam} onSaved={setSam} /> : null}
      {tab === "results" ? (
        <>
          <WeeklyReports sam={sam} onSaved={setSam} />
          <ResultsTab canManage={sam.can_manage} />
        </>
      ) : null}
      {tab === "settings" ? (
        <>
          <SettingsForm sam={sam} onSaved={setSam} />
          <BookingWebhookCard canManage={sam.can_manage} />
        </>
      ) : null}
    </div>
  );
}
