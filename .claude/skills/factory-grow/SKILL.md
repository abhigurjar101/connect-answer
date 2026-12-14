---
name: factory-grow
description: Grows the Connect Answer developer factory from evidence - logs each delivered change (lane, verify rounds, review findings, rework, human minutes), then turns repeats into a skill, agent, check or invariant, and widens or narrows lanes on data. Use after a change merges, after an incident or escaped defect, when the same instruction was given twice, or when the user asks to improve the factory.
---

# Grow the factory

The factory grows with the product, one evidenced step at a time. It never grows ahead of a need.

## 1. Log the run

Append one row to `.ai/factory/log.md`:

| Date | Change | Lane | Verify rounds | Review findings (fixed/false) | Rework after PR | Human minutes | Lesson |

Ask the user for human minutes if you do not know them. Leave a cell blank rather than guess.

## 2. Look for a pattern

Read the last 10 rows of the log and `.ai/factory/backlog.md`. Act only when there is evidence:

| Evidence | Growth step |
|---|---|
| The same instruction given in two runs | Add it to the right skill, or a new skill under `.claude/skills/` |
| The same review finding twice | Add an automated check (ruff rule, import-linter contract, architecture test) so the reviewer no longer has to find it |
| An escaped defect or incident | An invariant scenario (`invariant-scenario` skill) first, then the fix |
| A role repeatedly needs different tools or context | Adjust its file in `.claude/agents/` |
| A new red area appears (module with money, PHI exchange, identity) | Add its path to `[red]` in `.ai/factory/lanes.toml` |
| 10 consecutive green-lane PRs of one kind with no rework | Propose widening green to that kind of path |
| Any rework or defect from a green PR | Narrow green back |
| Dispatch, not review, is the bottleneck for 2-3 weeks | Propose the next stage in the policy page (parallel implementers, saved workflows, orchestrator pilot) |

## 3. Make the change

- One growth step per PR. Changes to `lanes.toml`, `scripts/factory/` or `.claude/settings.json` are red: the user approves them.
- Keep skills short and specific; prefer editing an existing skill over adding a near-duplicate.
- Record the decision and its evidence in `.ai/factory/backlog.md` (Done section) and update the stage table in `AIDocs/13-Agentic-Software-Factory/connect-answer-ai-factory.md` when a stage changes.

## 4. Never

- Loosen a gate to make a run pass.
- Add an orchestrator, framework or vendor tool without a measured bottleneck and the user's decision.
- Store real PHI, tenant data or secrets in the log.
