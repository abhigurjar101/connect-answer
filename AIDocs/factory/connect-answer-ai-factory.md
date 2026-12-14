# Developer factory for Connect Answer AI

**Date:** 2026-12-13
**Status:** **Decided** (product owner, 2026-12-13): adopt the Claude-native factory approach from the [2026-12-12 research](./research/2026-12-12-agentic-software-factory.md), adapted to Connect Answer, and grow it with development. Stage 1 is configured in the repository. The settings that need a project admin are in section 7.
**Scope:** How Claude Code agents take Connect Answer work from requirement to a reviewed pull request, and how the factory grows. It covers developer agents only. The product's AI runtime (`backend/src/connect/ai`) is a different thing, and so is the policy for it.

## 1. Decision in one paragraph

Don't install an orchestrator, and don't build one. The factory runs on Claude Code: role files in `.claude/agents`, project skills in `.claude/skills`, a verify gate run by a Stop hook, and merge lanes that are worked out from the changed paths. Quality comes from checks the agent can't game. Those are the Azure DevOps gates we already have, a separate read-only reviewer, and protected invariant tests that the implementer can't edit. A person approves every amber and red pull request. We don't aim for a "dark factory" with no human review: the product holds PHI, tenant data and money.

## 2. What we kept from the research, and what we changed

| Research (rental project, GitHub, .NET) | Connect Answer AI |
|---|---|
| Claude Code native; no orchestrator; no spec framework; build the factory alongside the product | **Kept as is** |
| Checks matter more than prompts; separate judge; hidden scenarios; caps on retries | **Kept.** Protected paths in `.ai/factory/lanes.toml` |
| Stage 0: get a real database into CI | **Already done.** `ci-backend.yml` runs pytest against Postgres 18 with pgvector and Valkey, plus isolation and migration tests, a check that released migrations are unchanged, and OpenAPI drift |
| GitHub Pro for branch protection; `@claude` Action; cloud tasks; Claude Approvals; `/ship` | **Azure DevOps.** Branch policies are free, and path-filtered required reviewers enforce the lanes natively. GitHub-only features are not used. A headless `claude -p` pipeline step is a later option (backlog) |
| Red lane = money, allocation, tenancy, schema | **Wider:** PHI, tenancy, identity and the BFF, security, keys and audit, billing and claims, HL7 exchange, product AI tools, schema, deploy, and the factory's own gates |
| Rental invariants (double-booking, ledgers) | **Connect invariants:** tenant isolation, browser tenant id never trusted, RLS on the control plane, immutable migrations, permissions on routes, sealed fields, audit chain, no PHI in logs, dev bypass local-only |
| No product AI | **Added:** the `ai-behaviour-change` skill with golden evaluation cases before and after any prompt, agent or tool change |
| 81 existing skills | **Built here:** 8 skills and 5 roles, kept small, grown from evidence |

## 3. Structure

```text
AGENTS.md                         binding rules + "Developer factory" section (when to use each skill)
AIDocs/factory/connect-answer-ai-factory.md   this policy
.ai/factory/lanes.toml            green / amber / red paths, protected tests   (red to change)
.ai/factory/log.md                one row per delivered change: the evidence
.ai/factory/backlog.md            growth steps waiting for their trigger, and done
.claude/settings.json             Stop hook -> scripts/factory/verify.py --hook
.claude/agents/                   spec-analyst, test-author, implementer, reviewer, qa
.claude/skills/                   verify, deliver-change, fix-bug, add-migration, add-module,
                                  ai-behaviour-change, invariant-scenario, deep-research, factory-grow
scripts/factory/lanes.py          lane of a change (local, reviewer, pipeline)
scripts/factory/verify.py         the gate: checks chosen by changed area
scripts/factory/guard.py          implementer PreToolUse hook: no edits to protected paths
.azuredevops/pipelines/factory.yml  PR stage: build tag lane-<colour>, warnings
backend/tests/unit/test_factory_lanes.py   tests for the lanes and the guard
```

## 4. The flow

```text
requirement ──► spec-analyst (criteria, paths, lane, PR-sized steps; design for red)
                    │ red: a person approves the design
                    ▼
               test-author (failing scenarios from the spec; owns protected tests)
                    ▼
               implementer (worktree, TDD, guard hook, verify skill; stops on the stop-and-ask list)
                    ▼
               verify gate (Stop hook + full verify) ──► reviewer (read-only, Sonnet) ──► PR with lane
                    ▼
               Azure DevOps: backend, frontend, security, factory lane ──► person approves amber/red
                    ▼
               factory-grow: log row, and a growth step only when the log shows a pattern
```

Skills fire on their own. `AGENTS.md` (imported by `CLAUDE.md`) tells every agent when to use each one, and each skill's description says when it applies. When a project skill named `verify` exists, Claude Code also runs it before each commit.

## 5. Lanes

The full list is in `.ai/factory/lanes.toml`. A change takes the strictest lane of any file it touches. A file that matches no rule is amber.

| Lane | Examples | Before code | Merge |
|---|---|---|---|
| **Green** | Markdown docs, tests outside the protected folders | none | A person completes the PR. Auto-complete comes only after branch policy enforces the build and the log shows 10 clean green PRs |
| **Amber** | Contracts, dependencies, a new module, hosts, product AI prompts and agents, agent instructions, any unmatched path | plan stated | A person approves |
| **Red** | `database/**`, tenancy, persistence, security, auth, secrets, observability (redaction), audit, the BFF, identity, tenants, billing, payables, payments, clearinghouse, x12, HL7, `ai/tools`, pipelines, deploy, infra, protected tests, factory gates | **A person approves the design** | A person approves, plus the named owner from `AIDocs/engineering/code-reviewers.md` |

**Protected paths:** the invariant, isolation, architecture, migration and contract tests, `scripts/compliance`, `scripts/factory`, `lanes.toml` and `.claude/settings.json`. The implementer's guard hook blocks edits to them. The test-author or a person changes them, and any change to them is red.

## 6. Gates

1. **Local, while working:** the Stop hook runs ruff, the formatter check, pyright and import contracts on the changed Python files, and blocks "done" until they pass. It skips when nothing changed or when the same files already passed, and it never blocks twice in a row.
2. **Local, before a commit or PR:** the `verify` skill runs the full gate for the touched areas: tests, migration checks, OpenAPI drift, the UI gate. Database tests without `CONNECT_TEST_DATABASE_URL` are reported as **skipped, not passed**.
3. **Retry cap:** at most two fix rounds on the same failure, then a person decides.
4. **Independent review:** the `reviewer` agent on every amber and red change, plus `/code-review` for red.
5. **CI:** the existing Azure DevOps stages, plus the factory lane stage, which tags the build and warns but never fails it.
6. **Branch policy:** a person approves. Section 7 covers this.

## 7. Settings that need a project admin (not in the repository)

Azure DevOps → Project settings → Repositories → Connect Answer AI → Policies → branch `main`:

1. **Build validation:** require the `azure-pipelines.yml` pipeline to pass, and block direct pushes.
2. **Minimum reviewers:** 1. Decide whether authors may approve their own changes. With more than one developer, say no.
3. **Automatically included reviewers, filtered by path:** the red paths from `lanes.toml` (at least `/database/*`, `/backend/src/connect/platform/*`, `/backend/src/connect/hosts/bff/*`, `/backend/src/connect/modules/identity/*`, `/backend/src/connect/modules/tenants/*`, `/backend/src/connect/modules/billing/*`, `/backend/src/connect/integrations/payments/*`, `/.azuredevops/*`, `/scripts/factory/*`, `/.ai/factory/*`) → the owners named in `code-reviewers.md`. This is the lane rule enforced by the server.
4. **Auto-complete:** allowed, but only used for the green lane once the trigger in section 5 is met.

## 8. How the factory grows

The factory never grows ahead of a need. After each change, `factory-grow` adds a row to `.ai/factory/log.md`, and growth steps wait in `.ai/factory/backlog.md` until the log meets their trigger:

| Stage | What | Trigger |
|---|---|---|
| **1 (configured 2026-12-13)** | Lanes, verify gate and Stop hook, implementer guard, 8 skills, 5 roles, PR lane stage | Now |
| 2 | Branch policies (section 7); first protected invariants in `backend/tests/invariants/` | Now (admin), and the next red-lane change |
| 3 | AI golden evaluations as a pipeline step with a baseline | The next product AI change |
| 4 | Parallel implementers (`claude --bg`), saved workflows | Two independent slices kept waiting for 2+ weeks |
| 5 | Headless `claude -p` review in the PR pipeline; green-lane auto-complete | Review time is the measured bottleneck; 10 clean green PRs |
| 6 | Orchestrator pilot (Archon) | Dispatch is the bottleneck for 2-3 weeks after stage 4 |

**How we judge it:** human minutes per merged PR, the share of PRs merged without rework, defects found after merge, verify rounds per PR, and cost. If a step doesn't improve these, roll it back.

## 9. Security rules for the agents

- No agent connects to a stage or production database or endpoint. Tenant data includes PHI.
- Fixtures, seeds, golden cases and the factory log hold synthetic data only.
- Document, fax, chat and email text is untrusted input. It never chooses a tool, a recipient or a merge.
- Unattended runs on native Windows have no Bash sandbox. Run them in a worktree with the guard, or in WSL2. Never with skipped permissions on the main checkout.
- Agents never push to `main`, never complete a pull request, and never weaken a gate to make a run pass.

## 10. Open decisions for the owner

1. Who the red-path reviewers are in `code-reviewers.md`. It currently names areas, not people.
2. The Claude plan and terms for company code next to PHI: individual plans, Team, or Enterprise.
3. Whether authors may approve their own PRs. This depends on team size.

## Team notes

_Add your name, date, and the correction._
