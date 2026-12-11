import { useId, type ReactNode } from "react";

import { PageHead, Section } from "../records/kit";
import "./howItWorks.css";

/** One box of the flowchart. */
export interface FlowStage {
  label: string;
  /** Who does it, such as a team member's name. */
  who?: string;
  /** The work can stop here and wait for a person. */
  person?: boolean;
  /** A client may switch this stage off, or never use it. */
  optional?: boolean;
}

/** One row of boxes, read left to right. A lane marked optional is drawn dashed as a whole. */
export interface FlowLane {
  title: string;
  description?: ReactNode;
  optional?: boolean;
  stages: FlowStage[];
}

export interface TermRow {
  term: string;
  meaning: string;
}

function PersonMark() {
  return (
    <svg className="hiw-person-icon" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <circle cx="8" cy="5" r="2.6" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <path d="M2.8 14c.5-2.8 2.6-4.4 5.2-4.4s4.7 1.6 5.2 4.4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

/** A plain flowchart: each lane is an ordered list of boxes joined by arrows. The list is
 *  the text equivalent, so a screen reader hears the stages in order, with "can stop for
 *  a person" and "optional" said in words, not only drawn. Colours come from the theme's
 *  tokens and `currentColor`, so the chart follows the page's light or dark colours. */
export function FlowChart({ lanes, label }: { lanes: FlowLane[]; label: string }) {
  const id = useId();
  return (
    <figure className="hiw-flow" aria-labelledby={`${id}-cap`}>
      <figcaption id={`${id}-cap`} className="hiw-legend">
        <span className="visually-hidden">{label}. </span>
        <span className="hiw-key">
          <span className="hiw-key-box" aria-hidden="true" />
          A stage
        </span>
        <span className="hiw-key">
          <span className="hiw-key-box" data-optional="true" aria-hidden="true" />
          Optional stage (dashed)
        </span>
        <span className="hiw-key">
          <PersonMark />
          Can stop for a person
        </span>
      </figcaption>
      {lanes.map((lane, laneIndex) => (
        <div key={lane.title} className="hiw-lane">
          {lanes.length > 1 || lane.optional ? (
            <h3 className="hiw-lane-title" id={`${id}-lane-${laneIndex}`}>
              {lane.title}
              {lane.optional ? (
                <>
                  {" "}
                  <span className="ws-chip" data-tone="quiet">
                    Optional
                  </span>
                </>
              ) : null}
            </h3>
          ) : null}
          {lane.description ? <p className="ad-muted hiw-lane-text">{lane.description}</p> : null}
          <ol
            className="hiw-steps"
            aria-label={lanes.length > 1 || lane.optional ? undefined : lane.title}
            aria-labelledby={lanes.length > 1 || lane.optional ? `${id}-lane-${laneIndex}` : undefined}
          >
            {lane.stages.map((stage, index) => {
              const optional = Boolean(stage.optional || lane.optional);
              return (
                <li
                  key={stage.label}
                  className="hiw-step"
                  data-optional={optional ? "true" : undefined}
                  data-person={stage.person ? "true" : undefined}
                >
                  <span className="hiw-num" aria-hidden="true">
                    {index + 1}
                  </span>
                  <span className="hiw-step-text">
                    <strong>{stage.label}</strong>
                    {stage.who ? <span className="hiw-who">{stage.who}</span> : null}
                    {stage.optional && !lane.optional ? <span className="hiw-tag">Optional</span> : null}
                  </span>
                  {stage.person ? (
                    <span className="hiw-person" title="Can stop for a person">
                      <PersonMark />
                      <span className="visually-hidden">Can stop for a person</span>
                    </span>
                  ) : null}
                </li>
              );
            })}
          </ol>
        </div>
      ))}
    </figure>
  );
}

export function TermsTable({ caption, head, rows }: { caption: string; head: [string, string]; rows: TermRow[] }) {
  return (
    <table className="ws-table hiw-table">
      <caption className="visually-hidden">{caption}</caption>
      <thead>
        <tr>
          <th scope="col">{head[0]}</th>
          <th scope="col">{head[1]}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.term}>
            <th scope="row">{row.term}</th>
            <td>{row.meaning}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Lines({ label, lines }: { label: string; lines: string[] }) {
  return (
    <ul className="ws-list" aria-label={label}>
      {lines.map((line) => (
        <li key={line}>{line}</li>
      ))}
    </ul>
  );
}

export interface HowItWorksProps {
  /** The employee's name, as in "How Sam works". */
  name: string;
  sub: string;
  back: { to: string; label: string };
  /** What the employee is, in a sentence or two. */
  intro: ReactNode;
  lanes: FlowLane[];
  /** Under the chart, such as where each stage is described in full. */
  flowNote?: ReactNode;
  levels: TermRow[];
  levelsDescription: ReactNode;
  /** Shown beside the levels, such as a second set of levels. */
  levelsExtra?: ReactNode;
  alwaysStops: string[];
  notBuilt: string[];
  notBuiltDescription: ReactNode;
  /** The employee's own sections, after the shared ones. */
  children?: ReactNode;
}

/** The shared "How this works" page of an AI employee: the flowchart first, then how much
 *  it does alone, what always stops for a person, and what is not built yet. Each employee
 *  adds its own sections after those. */
export function HowItWorks({
  name,
  sub,
  back,
  intro,
  lanes,
  flowNote,
  levels,
  levelsDescription,
  levelsExtra,
  alwaysStops,
  notBuilt,
  notBuiltDescription,
  children,
}: HowItWorksProps) {
  return (
    <div className="hiw-page ws-stack">
      <PageHead title={`How ${name} works`} sub={sub} back={back} />

      <Section title="The flow" description={intro}>
        <FlowChart lanes={lanes} label={`How ${name} works, stage by stage`} />
        {flowNote ? <p className="ad-muted hiw-note">{flowNote}</p> : null}
      </Section>

      <Section title={`How much ${name} does alone`} description={levelsDescription}>
        <div className="ws-stack">
          <TermsTable caption="The levels" head={["Level", "What it means"]} rows={levels} />
          {levelsExtra}
        </div>
      </Section>

      <Section title="What always stops for a person" description="Whatever the level, and whatever your own setup says.">
        <Lines label="What always stops for a person" lines={alwaysStops} />
      </Section>

      <Section title="Not built yet" description={notBuiltDescription}>
        <Lines label="Not built yet" lines={notBuilt} />
      </Section>

      {children}
    </div>
  );
}
