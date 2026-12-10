import { Link } from "react-router";

import { dateTimeText, words } from "../records/format";
import { useLoad, useSaver } from "../records/hooks";
import { Chip, DataTable, Facts, Section, States, TableCard, type Column, type Tone } from "../records/kit";
import {
  fetchCapabilities,
  fetchDetectors,
  fetchOutside,
  fetchSettings,
  OUTCOME_TEXT,
  RISK_TEXT,
  saveSettings,
  SOURCE_TEXT,
  STATUS_TEXT,
  type Capabilities,
  type Detector,
  type Outside,
  type Settings,
  type Status,
} from "./api";

/** The pieces the Connect Intelligence screens share. */

const STATUS_TONE: Partial<Record<Status, Tone>> = {
  new: "accent",
  reviewing: "accent",
  approved: "good",
  applied: "good",
  measured: "good",
  dismissed: "quiet",
  expired: "quiet",
  snoozed: "quiet",
  simulated: "accent",
  validated: "accent",
  rolled_back: "quiet",
};

export function StatusChip({ status, label }: { status: Status; label?: string }) {
  return <Chip tone={STATUS_TONE[status]}>{label || STATUS_TEXT[status] || words(status)}</Chip>;
}

export function RiskText({ risk }: { risk: string }) {
  return <>{RISK_TEXT[risk] ?? words(risk)}</>;
}

/** Said in place of every suggestion while Connect Intelligence is stopped. */
export function StoppedBanner({ stoppedBy }: { stoppedBy: string }) {
  return (
    <p className="ws-banner" role="status">
      Connect Intelligence is stopped by {stoppedBy}. It finds nothing new and shows no suggestions until it is switched on again.
    </p>
  );
}

/** "Not enough data (12 of 30)" is a normal state while records build up, not an error. */
export function outcomeText(detector: Detector): string {
  if (!detector.last_outcome) return "Not run yet";
  if (detector.last_outcome === "not_enough_data") return `Not enough data (${detector.last_sample} of ${detector.min_sample})`;
  return OUTCOME_TEXT[detector.last_outcome] ?? words(detector.last_outcome);
}

const detectorColumns: Column<Detector>[] = [
  {
    key: "label",
    label: "Detector",
    head: true,
    cell: (row) => (
      <span className="ws-stack">
        <strong>{row.label}</strong>
        <span className="ws-muted">{row.description}</span>
      </span>
    ),
  },
  { key: "scope", label: "Area", cell: (row) => words(row.scope) },
  { key: "last_run_at", label: "Last looked", cell: (row) => (row.last_run_at ? dateTimeText(row.last_run_at) : "Not yet") },
  { key: "outcome", label: "Outcome", cell: (row) => outcomeText(row) },
  { key: "sample", label: "Sample", align: "end", cell: (row) => row.last_sample.toLocaleString() },
  { key: "needed", label: "Needed", align: "end", cell: (row) => row.min_sample.toLocaleString() },
  { key: "window", label: "Window", cell: (row) => `${row.window_days} days` },
  { key: "note", label: "Note", cell: (row) => row.last_note },
];

/** The detectors and their latest run. */
export function DetectorsTable({ tenantId }: { tenantId: string }) {
  const state = useLoad(() => fetchDetectors(tenantId), [tenantId]);
  return (
    <TableCard
      title="Detectors"
      description="What each detector looks for, when it last looked and what it found. Not enough data means it waits for more records."
      what="The detectors"
      state={state}
      columns={detectorColumns}
      rowKey={(row) => row.key}
      rows={(rows: Detector[]) => rows}
      empty="No detectors."
    />
  );
}

const outsideColumns: Column<Outside>[] = [
  { key: "source", label: "From", cell: (row) => SOURCE_TEXT[row.source] ?? words(row.source) },
  { key: "title", label: "Title", head: true, cell: (row) => row.title },
  { key: "status", label: "State", cell: (row) => words(row.status) },
  { key: "created_at", label: "Made", cell: (row) => (row.created_at ? dateTimeText(row.created_at) : "") },
];

/** Intake's own suggestions and AI agents' proposals, read only. Each is decided where it lives. */
export function OutsideTable({ tenantId }: { tenantId: string }) {
  const state = useLoad(() => fetchOutside(tenantId), [tenantId]);
  return (
    <TableCard
      title="From other screens"
      description="Read only. Intake's suggestions and AI agents' proposals are decided on their own screens."
      what="Suggestions from other screens"
      state={state}
      columns={outsideColumns}
      rowKey={(row) => `${row.source}-${row.id}`}
      rows={(rows: Outside[]) => rows}
      empty="Nothing from other screens."
      actions={(row) =>
        row.link ? (
          <Link className="ad-link" to={row.link} aria-label={`Open ${row.title}`}>
            Open
          </Link>
        ) : null
      }
    />
  );
}

const capabilityColumns: Column<Capabilities["items"][number]>[] = [
  {
    key: "label",
    label: "Capability",
    head: true,
    cell: (row) => (
      <span className="ws-stack">
        <strong>{row.label}</strong>
        <span className="ws-muted">{row.description}</span>
      </span>
    ),
  },
  { key: "kind", label: "Kind", cell: (row) => words(row.kind) },
  { key: "owner", label: "Module", cell: (row) => words(row.owner) },
  { key: "risk", label: "Risk", cell: (row) => <RiskText risk={row.risk} /> },
  { key: "approval", label: "Approval", cell: (row) => words(row.approval) },
  { key: "availability", label: "Available", cell: (row) => words(row.availability) },
];

/** What Connect Intelligence may read and propose, and anything wrong with that list. */
export function CapabilitiesTable({ tenantId }: { tenantId: string }) {
  const state = useLoad(() => fetchCapabilities(tenantId), [tenantId]);
  return (
    <Section title="Capabilities" description="What suggestions may use. A suggestion that needs a missing capability says so." pad={false}>
      <States state={state} what="The capabilities">
        {(found) => (
          <>
            {found.problems.length ? (
              <div className="ad-card-pad">
                <p className="ws-notice" role="status">
                  {found.problems.length === 1 ? "1 problem" : `${found.problems.length} problems`} in the list:{" "}
                  {found.problems.map((problem) => `${problem.capability}: ${problem.problem}`).join("; ")}
                </p>
              </div>
            ) : null}
            <DataTable caption="Capabilities" columns={capabilityColumns} rows={found.items} rowKey={(row) => row.id} empty="No capabilities." />
          </>
        )}
      </States>
    </Section>
  );
}

/** The organization's own on and off switch. Connect Answer staff can also stop it. */
export function SettingsSection({ tenantId, onChange }: { tenantId: string; onChange?: (settings: Settings) => void }) {
  const state = useLoad(() => fetchSettings(tenantId), [tenantId]);
  const saver = useSaver();
  const flip = (current: Settings) => {
    const next = !current.enabled;
    void saver.run(() => saveSettings(tenantId, next), next ? "Connect Intelligence is switched on." : "Connect Intelligence is switched off.", {
      confirm: next ? undefined : "Switch off Connect Intelligence for the whole organization? Detectors stop and suggestions are hidden until it is switched on again.",
      after: (saved) => {
        state.setData(saved);
        onChange?.(saved);
      },
    });
  };
  return (
    <Section title="Organization setting" description="Switches Connect Intelligence on or off for everyone in this organization.">
      <States state={state} what="The setting">
        {(settings) => (
          <div className="ws-stack">
            <Facts
              items={[
                ["Your organization", settings.enabled ? "On" : "Off"],
                ["Connect Answer", settings.staff_stopped ? `Stopped${settings.staff_reason ? `: ${settings.staff_reason}` : ""}` : "Not stopped"],
                ["Running now", settings.active ? "Yes" : `No, stopped by ${settings.stopped_by}`],
                ["Last changed", settings.enabled_changed_at ? dateTimeText(settings.enabled_changed_at) : ""],
              ]}
            />
            {settings.staff_stopped ? (
              <p className="ws-notice" role="status">
                Connect Answer stopped it for your organization. Contact us to have it resumed.
              </p>
            ) : null}
            <div className="ws-actions">
              <button
                type="button"
                className={settings.enabled ? "button button-secondary" : "button"}
                disabled={saver.busy}
                onClick={() => flip(settings)}
              >
                {settings.enabled ? "Switch off" : "Switch on"}
              </button>
            </div>
          </div>
        )}
      </States>
    </Section>
  );
}
