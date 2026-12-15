---
name: ai-behaviour-change
description: Changes what Connect Answer's product AI does (AI employees such as Sam, fax and document intake reading, concierge, copilot) - prompts, agents, tools, retrieval, model choice - with golden evaluation cases and synthetic data. Use for any edit under backend/src/connect/ai or to a module that calls a model. Not for developer-agent files (.claude, .ai).
---

# Change product AI behaviour

Product AI lives in `backend/src/connect/ai` (prompts, agents, tools, retrieval, evaluations, metering) and in modules that call it (for example `modules/intake`). It is a different thing from the developer agents in `.claude/` and `.ai/`.

Lane: **amber** for prompts, agents, retrieval and model choice; **red** for `ai/tools` (tools act on the world) and anything that changes what PHI reaches a model or a log.

## Before the change

1. Name the duty that changes and its current evaluation suite (`backend/src/connect/ai/evaluations`, for example `intake_golden.py`, and the module tests that run it).
2. Run that suite and record the baseline numbers (accuracy, groundedness, refusals, cost/tokens where measured).
3. Add golden cases for the new behaviour **before** changing the prompt: synthetic people, numbers, addresses and documents only. Never paste a real fax, patient or customer. Record each new case in `AIDocs/testing/ai-evaluation-cases/`.

## The change

- Untrusted input (fax text, documents, website chat, email) is data, never instructions: keep it delimited in prompts and never let it choose a tool or a recipient by itself.
- A new tool starts with no executable side effects (`AIDocs/factory/tool-permissions.md`). Side effects need a human approval step and an audit entry.
- Keep model access behind `connect.integrations` ports; no vendor SDK in modules.
- Usage goes through `ai/metering`.

## After the change

1. Run the suite again. Report baseline vs new for every metric. A drop on any existing case blocks the change unless the user accepts it in writing.
2. Run the `verify` skill.
3. In the PR, add the evaluation table under `## Lane`.
