---
name: deliver-change
description: The Connect Answer developer factory's conveyor for one feature, enhancement or blueprint phase slice - lane first, design for red work, protected scenarios, implementation in a worktree with TDD, verify gate, independent review, pull request with lane. Use when asked to build, implement, add or change product behaviour in this repository. For a defect use fix-bug instead.
---

# Deliver a change

One reviewable change per run. Policy: `AIDocs/13-Agentic-Software-Factory/connect-answer-ai-factory.md`.

## 1. Frame it (before code)

- Restate the requirement in one paragraph and list acceptance criteria as Given/When/Then.
- Find the governing docs: `AGENTS.md`, `AIDocs/03-Architecture/PlatformBlueprint/README.md` (decisions D-numbers), the module note in `AIDocs/04-Modules`.
- Predict the lane: list the paths you expect to touch and check them against `.ai/factory/lanes.toml`. The strictest file wins.
- If the slice is bigger than one pull request a person can review in about 15 minutes, split it and say how.

## 2. Lane rules

| Lane | Before code | Merge |
|---|---|---|
| Green (docs, tests only) | none | person completes the PR (auto-complete only once branch policy enforces the build) |
| Amber (new module, contract, dependency, product AI, hosts) | state the plan in the chat | person approves the PR |
| Red (PHI, tenancy, identity, money, schema, deploy, gates) | **write the design and get the user's explicit approval** | person approves the PR; second reviewer from `AIDocs/10-EngineeringStandards/code-reviewers.md` |

Stop and ask (any lane) when the change needs: a new table or column on an existing table, a new public endpoint, a new package, a new background job, a new kind of stored personal data, a change to row-level security, or a blueprint decision that does not exist yet.

## 3. Scenarios first

For red work, and for amber work that touches an invariant, dispatch the `test-author` agent with the acceptance criteria (not your implementation plan). It writes failing tests in `backend/tests/invariants/` or the module's tests. The implementer does not edit protected tests.

## 4. Implement

- Dispatch the `implementer` agent (worktree isolation), or do it in a worktree yourself for small changes.
- Red-green TDD: a failing test, the least code to pass, refactor.
- Use the specialised skills when they apply: `add-migration`, `add-module`, `ai-behaviour-change`.
- Keep `AGENTS.md` boundaries: domain imports no FastAPI/SQLAlchemy/Pydantic; tenant data only through `get_databases(settings).tenant(tenant_id)`; tenant id from the principal, never the browser; synthetic data only.

## 5. Gate

Run the `verify` skill. Fix until it passes (at most two rounds per failure, then report). Export OpenAPI when the API changed.

## 6. Review

Dispatch the `reviewer` agent on the diff (it is read-only and checks against AGENTS.md, the blueprint and the lane). Fix what it confirms. For red work also run `/code-review` and list its findings.

## 7. Pull request

- Commit only when the user asked. Branch `<person>/<topic>` (the team's convention); never push to `main`.
- Fill `.azuredevops/pull_request_template.md`. Add a `## Lane` section with the output of `scripts/factory/lanes.py --committed-only`, the verify summary, and what was skipped.
- The PR stage tags the build `lane-<colour>`; a person completes amber and red PRs.

## 8. Close the loop

Run `factory-grow` after the change merges or when anything in this run went wrong or was repeated.
