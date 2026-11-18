import { useState } from "react";
import type { KeyboardEvent } from "react";
import { Link } from "react-router-dom";

import { workflowPreviews, workflowRuns, workflows, workforceCount } from "../workforce";
import { ArrowIcon, Reveal, SectionHeading } from "./primitives";
import { WorkflowLive } from "./WorkflowLive";

/** AI employees, shown one workflow at a time in the order the work happens. */
export function Workforce() {
  const [active, setActive] = useState(0);
  const current = workflows[active] ?? workflows[0];
  if (!current) {
    return null;
  }
  const preview = workflowPreviews[current.id];

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    event.preventDefault();
    const step = event.key === "ArrowRight" ? 1 : -1;
    const next = (active + step + workflows.length) % workflows.length;
    setActive(next);
    const target = workflows[next];
    if (target) document.getElementById(`workflow-tab-${target.id}`)?.focus();
  };

  return (
    <section className="section" id="ai-employees">
      <div className="wrap">
        <Reveal>
          <SectionHeading
            eyebrow="AI employees for DME, medical and business teams"
            lede="Each AI employee does one job, says that it is an AI, and brings in a person when the work calls for one. Pick a workflow to see who does what, in order. Not in healthcare? Any business can register and hire AI employees."
          >
            Pick a workflow. <em>Meet the team that runs it.</em>
          </SectionHeading>
        </Reveal>

        <div
          className="workflow-tabs"
          role="tablist"
          aria-label="Workflows"
          onKeyDown={onKeyDown}
        >
          {workflows.map((workflow, index) => (
            <button
              key={workflow.id}
              type="button"
              role="tab"
              id={`workflow-tab-${workflow.id}`}
              aria-selected={index === active}
              aria-controls="workflow-panel"
              tabIndex={index === active ? 0 : -1}
              onClick={() => setActive(index)}
            >
              {workflow.label}
            </button>
          ))}
        </div>

        <div
          className="workflow-panel"
          role="tabpanel"
          id="workflow-panel"
          aria-labelledby={`workflow-tab-${current.id}`}
          key={current.id}
        >
          <p className="workflow-line">{current.line}</p>
          <WorkflowLive workflow={current} run={workflowRuns[current.id]} preview={preview} />
          <div className="workflow-foot">
            <p className="workflow-handoff">{current.handoff}</p>
            <button
              type="button"
              className="text-link workflow-ask"
              data-open-chat={`Tell me about the ${current.label.toLowerCase()} workflow`}
            >
              Ask about this workflow <ArrowIcon />
            </button>
          </div>
        </div>

        <p className="workflow-one-system">
          <strong>One system, one record.</strong> AI employees work inside Connect Answer, on the
          same order your staff see. Nothing is copied into a second system afterwards.
        </p>

        <div className="workflow-more">
          <p className="fine-print">
            In pilot means being tested with clients now. Next up and Roadmap are planned and not
            available yet.
          </p>
          <Link className="text-link" to="/ai-employees">
            See all {workforceCount} AI employees <ArrowIcon />
          </Link>
        </div>
      </div>
    </section>
  );
}
