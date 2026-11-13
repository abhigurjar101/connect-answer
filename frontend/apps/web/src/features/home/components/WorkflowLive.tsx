import { useEffect, useRef, useState } from "react";

import { statusTone } from "../content";
import type { Workflow, WorkflowPreview as Preview, WorkflowRun } from "../workforce";
import { Chip, ToneDot } from "./primitives";
import { WorkflowPreview } from "./WorkflowPreview";

const STEP_MS = 2400;
const HOLD_MS = 4500;

type StepState = "done" | "active" | "todo";

/**
 * Plays one sample piece of work through a workflow, step by step, on a loop.
 * It starts when scrolled into view, can be paused, and a step can be clicked
 * to jump to it. Everything shown is invented sample data.
 */
export function WorkflowLive({
  workflow,
  run,
  preview,
}: {
  workflow: Workflow;
  run?: WorkflowRun;
  preview?: Preview;
}) {
  const root = useRef<HTMLDivElement>(null);
  const total = workflow.steps.length;
  // Number of finished steps; the step at this index is the one in progress.
  const [done, setDone] = useState(0);
  const [paused, setPaused] = useState(false);
  const [inView, setInView] = useState(false);

  useEffect(() => {
    const node = root.current;
    if (!node || typeof IntersectionObserver === "undefined") {
      setInView(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => setInView(entries.some((entry) => entry.isIntersecting)),
      { threshold: 0.25 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const playing = Boolean(run) && inView && !paused;

  useEffect(() => {
    if (!playing) return;
    const timer = window.setTimeout(
      () => setDone((value) => (value >= total ? 0 : value + 1)),
      done >= total ? HOLD_MS : STEP_MS,
    );
    return () => window.clearTimeout(timer);
  }, [playing, done, total]);

  const stateOf = (index: number): StepState =>
    !run ? "done" : index < done ? "done" : index === done ? "active" : "todo";

  return (
    <div className="workflow-live" ref={root} data-playing={playing}>
      <ol className="workflow-steps" data-live={Boolean(run)}>
        {workflow.steps.map((step, index) => (
          <li key={step.name} data-state={stateOf(index)}>
            <span className="workflow-index">Step {index + 1}</span>
            <h3>
              {run ? (
                <button
                  type="button"
                  onClick={() => setDone(index)}
                  aria-label={`Play from step ${index + 1}, ${step.name}`}
                >
                  {step.name}
                </button>
              ) : (
                step.name
              )}
            </h3>
            <p>{step.text}</p>
            <Chip tone={statusTone[step.status]}>{step.status}</Chip>
          </li>
        ))}
      </ol>

      <div className="workflow-stage" data-solo={!run || !preview}>
        {run ? (
          <div className="run">
            <div className="run-head">
              <p>
                <span className="run-live" data-on={playing} aria-hidden="true" />
                <span className="preview-tag">Sample run</span>
                <strong>{run.subject}</strong>
              </p>
              <button
                type="button"
                className="run-toggle"
                onClick={() => setPaused((value) => !value)}
                aria-pressed={paused}
              >
                {paused ? "Play" : "Pause"}
              </button>
            </div>
            <ol className="run-feed">
              {run.events.map((event, index) => {
                const state = stateOf(index);
                const role = workflow.steps[index]?.name;
                return (
                  <li key={event.done} data-state={state} aria-hidden={state === "todo"}>
                    {state === "active" ? (
                      <span className="run-spinner" aria-hidden="true" />
                    ) : (
                      <ToneDot tone={event.tone} />
                    )}
                    <span>
                      <strong>{role}</strong>
                      {state === "active" ? `${event.working}…` : event.done}
                    </span>
                  </li>
                );
              })}
            </ol>
          </div>
        ) : null}
        {preview ? <WorkflowPreview preview={preview} /> : null}
      </div>
    </div>
  );
}
