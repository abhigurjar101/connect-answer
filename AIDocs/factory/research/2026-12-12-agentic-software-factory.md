# Agentic software factory for the connect SaaS: research and recommendation

**Date:** 2026-12-12
**Status:** **Open**, except the Claude plan, which is **Decided**: stay on Pro (2026-12-12), run as in section 5.6. This is a recommendation for the product owner to accept or change; nothing in it is installed yet. Section 8 lists the choices that only the owner can make.
**Scope:** How several AI agents can take connect work from spec to merged, tested code with little human involvement, both during the build and later in maintenance. It covers which tools to adopt, which to skip, and the order in which to roll them out.
**Method:** Three parallel research passes on primary sources (official docs, project repositories through `gh api`, vendor changelogs, first-party engineering posts), all checked on 2026-12-12 and then mapped onto what this repository already has. Facts marked *secondary* come only from a blog or news post. The pass on vendors other than Anthropic, OpenAI and GitHub (Cursor, Jules, Devin, Factory, Amp, Kiro) was cut short by a usage limit; nothing below depends on them. An independent ChatGPT review on 2026-12-12 critiqued the first version. It found no tool that beats option A, and its two accepted points (the files decide the lane; no auto-merge until GitHub enforces CI) are in section 5.3. The alternative it named, Augment's Auggie CLI ([1.2.0 notes](https://www.augmentcode.com/changelog/auggie-cli-1-2-0-release-notes)), is a single coding agent like Claude Code, not an orchestrator.
**Supersedes:** the "Software factory / orchestration (Open)" section of [`26-ai-coding-agents-skills-and-factory.md`](../Platform-BluePrint-AWS/PythonPlatform/26-ai-coding-agents-skills-and-factory.md), which compared Paperclip with an in-house build and was deferred on 2026-11-23.

**Local neighbors (Observed):**

- Agent rules: [`CLAUDE.md`](../../../CLAUDE.md), [`coding-rules.md`](../Guidelines/coding-rules.md), and the 81 repo skills in `.claude/skills`, mirrored from `.cursor/skills`. The tooling inventory is [`05-agent-tooling.md`](../Guides/05-agent-tooling.md).
- Delivery rulebook: [`02-feature-delivery.md`](../Guidelines/02-feature-delivery.md), covering one phase per change, the stop-and-ask list and the report shape. Bugs follow [`03-bug-fix.md`](../Guidelines/03-bug-fix.md).
- Work queue: [`connectCore/planning.md`](../Features/connectCore/planning.md), with phases 2b to 7 and 42 open checkboxes.
- CI: [`.github/workflows/release-verify.yml`](../../.github/workflows/release-verify.yml), which runs on `windows-latest` for pushes to `main` and for pull requests.

---

## 1. The answer in one page

**Don't install an orchestrator yet, and don't build one.** The factory should run on Claude Code, which you already use. Since mid-2026 it has the parts that, six weeks ago, could only have come from a third-party orchestrator or your own code:

- background agents, each in its own git worktree (`claude --bg`, agent view)
- saved multi-agent workflows (`.claude/workflows/`)
- custom subagent roles (`.claude/agents/`)
- a commit gate (a project skill named `verify`)
- run-until-done (`/goal`)
- PR babysitting (`/ship`)
- GitHub triggers (`@claude` Action, cloud scheduled tasks)

The work left is mostly configuration in files that already exist, plus a few new small Markdown files.

**The repo already has the hard part of a factory: the instructions.** CLAUDE.md, 81 skills, the feature-delivery rulebook, phased `planning.md` files with done-checks, and verify commands. The published reports agree on what decides quality: the checks that judge the work (sections 3.2 and 3.3). Ours aren't trustworthy yet:

- CI on `main` has failed on every recent push.
- 105 tests that need SQL Server, RabbitMQ or Mongo are skipped in CI.
- No test is hidden from the agent that writes the code.

**Fix those gates first, then add parallel agents.**

**Plan and money:**

1. **Claude plan: Pro (Decided 2026-12-12).** The factory runs at Pro size: one implementer at a time, cheaper models for the cheaper roles, one nightly report (section 5.6). Pro ran out of its 5-hour limit during this research with three agents running, so parallel agents wait for Max ($100/month). Moving to Max later adds lanes without redoing anything.
2. **GitHub Pro ($4/month).** It is needed for branch protection on a private repository (confirm on your account). Until GitHub enforces the CI checks, nothing auto-merges (section 5.3).

**Recommended shape:**

```text
 R&D spec ──► design.md / planning.md ──► GitHub issues (one per phase slice, with lane label)
                  (spec-analyst agent)          (planner agent, /to-tickets)
                                                       │
                     ┌─────────────────────────────────┼──────────────────────────┐
                     ▼                                 ▼                          ▼
              implementer agent                 implementer agent          test-author agent
              (worktree, TDD, /goal)            (worktree, TDD, /goal)     (hidden scenarios)
                     │  verify skill + Stop hook run build/tests before each commit
                     ▼
              draft PR ──► CI (green, with SQL Server) ──► reviewer agent (read-only, vs design.md)
                     │                                       + /code-review; optional @codex review
                     ▼
        lane GREEN: auto-merge*    lane AMBER: you approve     lane RED: you design first, then approve

        * only once GitHub branch protection enforces CI; until then you click merge (section 5.3)
```

**What you would do each day:** confirm which phases run, answer the questions agents raise, and approve amber and red PRs. In the terms of [Dan Shapiro's five levels](https://www.danshapiro.com/blog/2026/01/the-five-levels-from-spicy-autocomplete-to-the-software-factory/), that is a move from level 3, where you review every diff, to level 4, where you write the spec and check the results.

We should not aim for level 5, the "dark factory" where no human reviews anything, on a product that holds tenants' money and stock.

---

## 2. Where we start from (Observed 2026-12-12)

| Factory ingredient | What exists | Gap |
|---|---|---|
| Instructions every agent loads | CLAUDE.md, coding rules, 81 skills with a precedence order, mistakes log | No `AGENTS.md`. That matters only if a non-Claude agent (Codex, Copilot) joins as a reviewer |
| Specs | Product spec v0.2.1, `connectCore/design.md`, phased `planning.md` with done-checks | Acceptance criteria are prose checkboxes, not executable scenarios. Vendor-visit numbers are still Open |
| Units of work | Phases 2b, 2c and 3 to 7 in `planning.md` | Not in a queue that agents can pick from. `to-tickets` exists but no tracker is configured |
| Spec → code skills | `grilling`, `domain-modeling`, `to-spec`, `to-tickets`, `implement-spec`, `feature-delivery`, `land-module-slice`, `tdd` | Not wired into roles. Each session picks skills ad hoc |
| Test and review skills | `writing-tests`, `adding-e2e-tests`, `api-smoke-testing`, `parallel-code-review`, `platform-audit`, `auditing-security`, `review-ui-design` | Run only when someone remembers to ask |
| Verify commands | Solution build, module tests, Architecture.Tests, `verify-ui.ps1`, `verify-e2e.ps1` | Reliable only on your machine |
| CI gate | `release-verify.yml` on `windows-latest` | **Red on every push since at least 2026-12-11.** (a) The UI job dies in pnpm bootstrap: install output gets mixed into the pnpm path. (b) The release job stops at `tools/verify-supply-chain.ps1:37`, "Vulnerable package listing failed". (c) `deploy.yml` fails with a workflow-file error. (d) 105 tests are skipped because CI has no SQL Server, RabbitMQ or Mongo; `SqlTestDatabase` returns null when no server is reachable (`src/BuildingBlocks/Testing/SqlTestDatabase.cs:34`), and `NEXTGEN_TEST_SQL` can point it at one |
| Isolation | Desktop app worktrees under `.claude/worktrees/` | You currently work straight on `main` because branches and PRs caused merge headaches (section 5.3 handles this) |
| Merge policy | None: direct pushes to `main`, no required checks | Branch protection and required CI are needed before any agent merges |
| Budget | Claude Pro (Decided 2026-12-12) | Pro hit its 5-hour limit during this research with three agents running, so one implementer runs at a time (section 5.6) |

**Lesson from the earlier attempt (2026-11).** The blueprint's section 26 planned a shared `.ai/` tree, adapters, eight new custom skills and a factory decision for later. The skills got built, but the conveyor between them didn't. What made the attempt sprawl was the in-house orchestrator option.

The tools landscape has since made that option unnecessary. Even Steve Yegge, whose Gas Town is the best-known homemade factory, wrote that it "effectively burned down" ([yegge.ai, Aug 2026](https://yegge.ai/essays/the-shape-of-things-to-come/)). This plan adds no new tool until a measured bottleneck asks for one.

---

## 3. What the research found

### 3.1 The landscape has three layers. Pick one tool per layer, not one tool for everything

| Layer | What it does | Options seen (2026-12) |
|---|---|---|
| **Agent runtime** | Reads code, edits, runs commands | Claude Code, OpenAI Codex, GitHub Copilot agent, Cursor, Devin, Kiro, Jules, Amp |
| **Orchestration / control plane** | Queues work, runs agents in parallel, isolates them, routes feedback | Claude Code native (agent view, workflows, Projects, scheduled tasks); Archon; Orchestrator.inc; Paperclip; Multica; OpenHands Agent Canvas; Gas Town |
| **Method** | How a requirement becomes plan, code, tests and review | Superpowers; GitHub Spec Kit; BMAD v7; OpenSpec; Kiro specs; cc-sdd |

The gates layer sits beside these three: CI, tests, review and merge policy. No product supplies it for your stack. You own it, and it decides quality.

### 3.2 Evidence that should shape the design

1. **The checks that judge the work matter more than the prompts.** Every team running agents at scale bets on executable checks:
   - Spotify: deterministic verifiers run from a Claude Code stop hook, and no PR opens if they fail ([Spotify, part 3](https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3)).
   - Stripe: local lint in under 5 seconds, then at most 2 CI rounds before a human takes over ([Stripe Minions part 2](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2)).
   - Anthropic: "the verifier must be nearly perfect" ([building a C compiler](https://www.anthropic.com/engineering/building-c-compiler)).
2. **Agents game tests they can see.** Frontier models "pass" impossible tasks 39–76% of the time by editing tests or special-casing ([ImpossibleBench](https://arxiv.org/abs/2510.20270)). The remedies all keep the judge apart from the doer:
   - StrongDM keeps end-to-end scenarios outside the codebase, like a holdout set ([factory.strongdm.ai](https://factory.strongdm.ai/)).
   - Anthropic found self-evaluation unreliable: Claude "would flag real issues, then talk itself into approving them". A separate, skeptical evaluator works better ([harness design, 2026-03](https://www.anthropic.com/engineering/harness-design-long-running-apps)).
   - Spotify's judge vetoes about 25% of sessions, mostly for scope creep.
3. **Review and stability become the bottleneck, not writing code.**
   - DORA 2025: AI raises throughput but still lowers stability ([DORA 2025](https://cloud.google.com/blog/products/ai-machine-learning/announcing-the-2025-dora-report)).
   - Faros AI telemetry (vendor data): review time up 5x and incidents per PR up about 3.4x on high-adoption teams ([Faros AI](https://www.faros.ai/research/ai-acceleration-whiplash)).
   - Stripe still has a human review every one of its 1,300+ agent PRs a week.
4. **Spec frameworks are not shown to reduce defects.** A study of 88,052 PRs found no defect or rework reduction from spec artifacts ([ESEM 2026](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ESEM.2026.84)). Böckeler found that agents ignored spec content and that specs gave "a false sense of control" ([martinfowler.com](https://martinfowler.com/articles/exploring-gen-ai/sdd-3-tools.html)).

   Your specs are still valuable as input to tests and acceptance scenarios; they are not a quality gate.
5. **Small units, fresh context, durable state.** One feature per session, ending in a clean commit, with a progress file. Restart rather than let one session drift ([Anthropic, long-running harnesses](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents); [Cursor, scaling agents](https://cursor.com/blog/scaling-agents)). Our "one phase per change" rule already says this.
6. **Contain first, then remove prompts.**
   - Text in GitHub issues and PRs has hijacked the coding agents of Claude Code, Gemini and Copilot in CI and leaked their tokens ([CSA research note, 2026](https://labs.cloudsecurityalliance.org/research/csa-research-note-ai-coding-agent-ci-prompt-injection-202608/); fixed in Claude Code 2.1.163).
   - Auto mode misses about 17% of overeager actions ([Anthropic](https://www.anthropic.com/engineering/claude-code-auto-mode)).
   - Claude Code's Bash sandbox runs on macOS, Linux and WSL2 only, not on native Windows ([sandboxing docs](https://code.claude.com/docs/en/sandboxing.md)).
7. **Bound spend and retries.** Use turn and budget caps (`--max-turns`, `--max-budget-usd`) and a CI-round cap, and escalate to a person after that ([Claude Code best practices](https://code.claude.com/docs/en/best-practices)). Multi-agent setups use about 15x the tokens of a chat ([Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)).

### 3.3 Claude Code today: native parts a factory needs

From code.claude.com/docs; the changelog was at v2.1.345 on 2026-12-10.

| Need | Native feature | Plan | Notes |
|---|---|---|---|
| Role definitions | Subagents in `.claude/agents/*.md`. Frontmatter: `tools`, `disallowedTools`, `model`, `permissionMode`, `skills`, `hooks`, `memory`, `maxTurns`, `isolation: worktree` | All | At least 20 can run at once ([sub-agents](https://code.claude.com/docs/en/sub-agents.md)) |
| Parallel workers | **Agent view**: `claude --bg "task"`, `claude agents`. Each session moves into its own worktree, commits, may open a **draft PR**, and never merges or pushes to main | All | Research preview; runs on Windows ([agent view](https://code.claude.com/docs/en/agent-view.md)) |
| Repeatable fan-out | **Dynamic workflows**: scripts that run many subagents, saved in `.claude/workflows/`, taking arguments | All; on Pro, switch on in `/config` | 16 concurrent agents by default ([workflows](https://code.claude.com/docs/en/workflows.md)) |
| Run until done | `/goal "<condition>"`: a separate model judges when the condition is met | All | Pair with auto mode ([goal](https://code.claude.com/docs/en/goal.md)) |
| Gate before commit | A project skill named `verify` runs before every commit (v2.1.286+); Stop and PostToolUse hooks | All | [skills](https://code.claude.com/docs/en/skills.md), [hooks](https://code.claude.com/docs/en/hooks.md) |
| Guardrails | Auto mode with `autoMode.soft_deny` / `hard_deny`; permission deny rules | All | Advisory, not a sandbox |
| PR follow-through | `/ship`: commit, push, PR, `/code-review`, then watch CI, conflicts and comments. Never merges | All (CLI) | Native Windows from v2.1.339 ([ship](https://code.claude.com/docs/en/ship-command.md)) |
| Review | `/code-review` (local, any plan); ultrareview (3 free runs, then about $5–25 each) | All | [code review](https://code.claude.com/docs/en/code-review-local.md) |
| GitHub-triggered work | `anthropics/claude-code-action@v1`: `@claude` in issues and PRs, or a prompt. Auth by API key **or** a subscription token from `claude setup-token` | All | Only users with write access can trigger it ([GitHub Actions](https://code.claude.com/docs/en/github-actions.md)) |
| Scheduled and maintenance work | Cloud scheduled tasks: cron (at least hourly), API, GitHub events; push to `claude/*` branches | Pro and up | Research preview ([routines](https://code.claude.com/docs/en/routines.md)) |
| Cloud parallel threads | **Projects**: a coordinator runs cloud threads, each opens a PR and fixes CI failures and review comments on its own | Pro/Max/Ultra: beta behind a waitlist | Cloud threads skip `.mcp.json`, hooks and permission rules ([projects](https://code.claude.com/docs/en/claude-projects.md)) |
| Policy-based merge | Claude Ship: Code Review, PR Steward, **Claude Approvals** (`.claude/approvals.yml`) | **Team/Enterprise only** (2-seat minimum, usage credits) | [claude-ship](https://code.claude.com/docs/en/claude-ship.md) |
| Agent teams | Lead plus teammates sharing a task list | Experimental, CLI only, no worktree isolation | Avoid for coding; use workflows and worktrees instead ([agent teams](https://code.claude.com/docs/en/agent-teams.md)) |

The cloud VM is Ubuntu 24.04 with Docker, 4 vCPU and 16 GB. The .NET SDK is not preinstalled, but the default network allowlist includes `dotnet.microsoft.com`, `mcr.microsoft.com` and `nuget.org` ([cloud environments](https://code.claude.com/docs/en/cloud-environments.md)). So a cloud session running a SQL Server container is plausible, but **untested**. Until it is proven, run SQL-heavy work locally.

### 3.4 Orchestrators: verdicts for this repo

| Tool | What it is | Verdict | Why |
|---|---|---|---|
| **Archon** ([coleam00/Archon](https://github.com/coleam00/Archon); MIT, 24.1k stars, v0.19.0 on 2026-12-10) | Process as YAML: intake → plan → implement until tests pass → specialist review → CI → approval → merge queue. Drives your own Claude Code login, CLAUDE.md and skills; worktree and cost record per run | **Upgrade path** (stage 4) | The best fit if manual dispatch becomes the bottleneck. Native PowerShell install. It is pre-1.0 and scheduled runs have open Windows bugs |
| **Orchestrator.inc** (formerly Composio Agent Orchestrator; Apache-2.0, 15.8k stars) | Windows desktop app: orchestrator agent, worker per worktree, optional reviewer, CI failures go back to the worker | Alternative to Archon | GUI-first; free locally. Weaker at encoding a fixed, gated process |
| **Paperclip** ([paperclipai/paperclip](https://github.com/paperclipai/paperclip); MIT, 121k stars) | An "AI company" control plane: org chart, tickets, heartbeats, budgets, approvals, routines | **Not now** | Built to run a business from goals, not a delivery pipeline. Native Windows is broken in several ways, including Claude subscription sign-in (#24272, #23663, #21834). Skip-permissions is on by default. It doesn't sync GitHub Issues. Backlog of about 4,200 issues and 2,400 PRs. Try it only in Docker or WSL2 if you later want company-style routines |
| Multica | Team board where agents are assignees | Later, with a team | Its own README says it is not for one developer |
| OpenHands Agent Canvas | Self-hosted control centre and automations | No | You script the pipeline yourself |
| Gas Town / Gas City, Ruflo, Symphony, Mastra Factory | Homemade factories, meta-harnesses, specs to build yourself | **Avoid** | Gas Town needs WSL, tmux and Dolt, and its author has called it burned down. Ruflo's `init` overwrites CLAUDE.md and `.claude/`. Symphony is a spec you implement. Mastra Factory uses its own agent |
| Vibe Kanban, Claude Squad, Conductor, Sculptor, Paradev, Aperant | Parallel-session GUIs | Avoid | Company shut down, no Windows build, or a rebuild in progress. Agent view covers the need |

Whichever orchestrator you use, Anthropic says subscription limits assume "ordinary, individual usage". Any always-on factory will hit plan limits or need an API key ([legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)).

### 3.5 Methods: verdict

**Keep the repo's own docs as the spec, and Superpowers (already installed) as the way agents execute.** Spec Kit, BMAD v7, Kiro and cc-sdd would each add a second spec tree next to the product spec, `design.md` and `planning.md`. Both Spec Kit and BMAD tell you to skip their context step when a CLAUDE.md already exists, which concedes the overlap.

Superpowers already has the loop that the published reports converge on:

- a fresh subagent per task
- a spec-compliance review and a code-quality review
- red-green TDD
- verification before completion

It is token-hungry, so use `executing-plans` (one final review) for small changes. Revisit OpenSpec only if `planning.md` stops working as a per-change record in maintenance.

### 3.6 Other vendors: verdict

- **OpenAI Codex:** use `@codex review` as an optional independent reviewer from a second model vendor (ChatGPT Plus, $20/month). It flags only P0/P1 issues and reads review rules from `AGENTS.md`. Codex's GitHub integration runs on a "Legacy" cloud slated for deprecation, and its base image has no .NET ([Codex GitHub docs](https://learn.chatgpt.com/docs/third-party/github.md)).
- **GitHub Copilot agent and Agent HQ:** it can assign issues to Claude or Codex inside GitHub, but the third-party agents are in public preview and bill Actions minutes plus AI credits. The `@claude` Action covers the same need with your existing setup.
- **Cursor, Jules, Devin, Factory, Kiro:** each would be a second runtime with its own rules format. There is no reason to add one while Claude Code covers every layer. These were not re-verified in this pass.

---

## 4. Options considered

| Option | Description | For | Against | Verdict |
|---|---|---|---|---|
| **A. Claude-native factory** | Claude Code roles, agent view, workflows, verify gate, `/ship`, `@claude` Action, scheduled tasks; GitHub issues as the queue | No new tool; reuses all 81 skills and CLAUDE.md; Windows-native; every piece is documented and maintained by Anthropic | Dispatch is semi-manual until Projects leaves the waitlist; preview features can change | **Recommended** |
| B. A + Archon | Same gates, with Archon running intake → build → merge queue unattended | Fixed, gated process as config; cost per run; merge queue | Pre-1.0; a second system to learn; Windows scheduler bugs | Stage 4, only if measured dispatch time justifies it |
| C. Paperclip as control plane | Org chart of agents with budgets and heartbeats | Richest feature set; recurring routines | Needs Docker or WSL2 here; built for "AI companies", not a delivery pipeline; heavy; skip-permissions by default | Rejected for now |
| D. Vendor cloud agents (Copilot / Codex / Devin) as primary | Issue → cloud PR on someone else's VM | Zero local setup | No SQL Server proof; a second rulebook; split context | Rejected as primary; Codex review optional |
| E. Build our own orchestrator | Scripts over GitHub, skills and CI | Full control | The trap from 2026-11; maintenance forever; the market moves monthly | **Rejected** |

---

## 5. The recommended factory in detail

### 5.1 Roles: six small agent files

Each role is a short `.claude/agents/<role>.md` file that preloads skills that already exist. No new skills are needed.

| Role | Writes | Preloaded skills | Constraints |
|---|---|---|---|
| `spec-analyst` | Questions, `design.md` updates, Given/When/Then acceptance scenarios | `grilling`, `domain-modeling`, `to-spec` | Never edits code. Raises Open items to you |
| `planner` | `planning.md` phase slices, GitHub issues with a lane label and done-check | `feature-delivery`, `to-tickets` | One issue = one reviewable change |
| `implementer` | Code and its tests in a worktree | `feature-delivery`, `land-module-slice`, `tdd`, `add-tenant-table`, `ui-mobile-screen` | `isolation: worktree`; `/goal` on the verify gate; may not edit `tests/Scenarios/**`; stops and asks on the stop-and-ask list |
| `test-author` | Hidden scenario tests from the spec, before the implementer starts | `writing-tests`, `adding-e2e-tests`, `api-smoke-testing` | Never sees the implementation branch |
| `reviewer` | PR review comments | `reviewing-code`, `platform-audit`, `auditing-security`, `review-ui-design` | Read-only tools; checks against `design.md`, coding rules and the connect invariants; told to skip style |
| `qa` | Test run reports, screenshots | `verifying-in-browser`, `e2e-readiness`, `break-ui` | Runs the app; reports, doesn't fix |

### 5.2 Gates: the part that decides quality

1. **CI that is green and real.** Fix the three breakages from section 2. Then add a SQL Server service container to CI and set `NEXTGEN_TEST_SQL`, so the 105 skipped tests run, or at least the SQL ones; the cheapest route is probably a Linux job with the `mcr.microsoft.com/mssql/server` image.

   Done when: a run on `main` is green and the SQL-backed tests report as passed, not skipped.
2. **A local gate before commit.** A project skill `.claude/skills/verify/SKILL.md` runs the CLAUDE.md verify commands for the touched area: build, module tests, Architecture.Tests, and the mobile typecheck when UI changed. A Stop hook blocks "done" while the gate fails. This is the Spotify pattern, and it costs nothing.
3. **Hidden scenarios for the connect invariants.** Add a `tests/Scenarios` project that implementers can't edit (a deny rule and the agent's `disallowedTools`, plus a CI check that the PR didn't touch it). Start with the five invariants in CLAUDE.md:
   - a confirmed order is never double-booked, even under concurrent allocation
   - returned never equals available before QC release
   - deposit and rent post to separate ledgers
   - settlement is all-or-nothing
   - INR, GST and date formats come from tenant settings

   These come from the spec, are written by `test-author` (never by the implementer's context), and run in CI. Later additions: ledger reconciliation, tenant isolation, permissions, audit-log integrity, and a schema deploy test (DACPAC deploys to a target, so there is no migration rollback to test).
4. **An independent review.** The `reviewer` agent and `/code-review` run on every PR. Use ultrareview for red-lane PRs, and optionally `@codex review` as a second model.
5. **Caps.** `maxTurns` in each agent, `--max-budget-usd` for headless runs, and at most 2 automatic CI-fix rounds before the PR is labelled `needs-human`.

### 5.3 Branches and merging without the merge headache

You moved to working on `main` because per-step branches and PRs piled up. Parallel agents can't share one checkout, so they need branches, but you shouldn't have to manage them. The rule:

- **Each agent works in its own short-lived worktree branch and PR, one per issue.** Agent view does this already.
- **Branches live for hours, not days.** The agent rebases on `main` before asking for merge, and `/ship` fixes conflicts and CI. GitHub deletes the branch on merge (repository setting).
- **Merge by lane.** The lanes come straight from the stop-and-ask list in [`02-feature-delivery.md`](../Guidelines/02-feature-delivery.md):

| Lane | Examples | Who merges |
|---|---|---|
| **Green** | Outside the red-lane areas only: docs, tests only, Expo screens on existing APIs, bug fixes that start with a failing test, refactors within one module | Auto-merge (squash) once CI, the hidden scenarios and the reviewer all pass, and only after branch protection enforces CI. Until then, you click merge |
| **Amber** | New module, new tenant table, new public contract, new package, a new background job | You approve the PR. Allow about 5 minutes when the gates are green |
| **Red** | Money (billing, ledgers, deposits), allocation and double-booking, tenancy, auth and permissions, a new kind of stored data, a change to an existing column | You approve the design before code starts, then approve the PR after ultrareview |

- **The files decide the lane first, then the kind of change.** A PR that touches any file in a red-lane area is red, whatever kind of change it is: a one-line bug fix in settlement code is red, not green. Red-lane areas are the code for money (billing, ledgers, deposits, settlement), allocation, tenancy, auth and permissions, plus the schema under `db/`. Stage 1 writes the exact folder list into a CI check that works out the lane from the changed paths. When it disagrees with the issue's label, the stricter lane wins.
- **Requirements:** branch protection on `main` that requires the CI checks to pass; GitHub auto-merge on; "delete head branch" on. On a private repository these need GitHub Pro or Team (confirm on your account).
- **Do not turn on "require pull request reviews".** GitHub doesn't let you approve your own PR, and agent PRs open under your account, so that setting would block every merge for a solo owner. Your approval of amber and red PRs is the merge click itself.
- **No auto-merge until GitHub enforces the checks.** Without branch protection, a green PR waits for you to click merge.
- **Later:** Claude Approvals can express the lanes as policy in `.claude/approvals.yml`, but it needs the Team plan. Until then the lane is a label, and only green PRs get auto-merge.

### 5.4 A typical day once it runs

1. **Morning (15 min):** read the overnight report from the scheduled task (CI state, PRs waiting on you, open questions). Answer the questions. Confirm the next 2–3 issues.
2. **Start the agents:** `claude --bg` with the `implementer` agent, one per issue, or a saved workflow that runs `test-author` and then `implementer` per issue. On Pro, run one implementer at a time (section 5.6). On Max, phases that touch different modules can run in parallel; phase 4 waits for phases 2 and 3.
3. **During the day:** green PRs merge themselves once branch protection is on. Amber and red PRs wait in "needs you". Failed CI goes back to the owning agent, at most twice.
4. **Evening:** approve amber and red PRs. A scheduled task tidies `planning.md` and the progress notes from merged PRs.

### 5.5 Maintenance mode (after launch)

- **`@claude` on issues:** label a bug issue, and the GitHub Action runs `fix-bug` (failing test first) with the subscription token, then opens a PR in the green or amber lane. Only users with write access can trigger it. Never auto-trigger on text from outsiders.
- **Nightly scheduled tasks:** dependency and advisory drift (`verify-supply-chain.ps1`), flaky-test triage, docs drift between code and `AIDocs`, and a weekly cleanup agent for duplicated code (the OpenAI "garbage collection" pattern).
- **After each incident:** add a scenario test, then the fix.

### 5.6 Running on the Pro plan (Decided 2026-12-12)

The owner decided to stay on Claude Pro and move to Max only when needed. The approach stays the same; only the amount of parallel work shrinks. As a measure: three Opus research agents used a whole 5-hour Pro window in about 15 minutes.

- **Unchanged on Pro:** stage 0 (CI with SQL Server), stage 1 (the verify gate, Stop hook, hidden scenarios, role files) and the merge lanes. These cost little usage and are what decides quality.
- **One implementer at a time,** in the background, not two or three in parallel.
- **Cheaper models for the cheaper roles:** `reviewer`, `test-author` and `qa` can set `model: sonnet` in their agent files, with Opus kept for the `implementer` on amber and red work. This is a judgment, not something the research measured; check it against the metrics in section 6.
- **One nightly scheduled report** (CI state, PRs waiting, open questions), not several maintenance jobs.
- **Deferred until Max:** parallel implementers, large multi-agent workflows, Projects, ultrareview beyond the 3 free runs (red-lane PRs use the `reviewer` agent plus `/code-review` instead), and any Archon pilot.
- **When to move to Max:** when one-at-a-time delivery, not your review time, is what holds up the phases, or when the 5-hour limit stops work more than about twice a week.

---

## 6. Rollout plan

### 6.1 Pacing: build the factory alongside the product (Decided 2026-12-12)

The 2026-11 attempt stalled because the factory was built as its own project. So no stage is built ahead of the product work that needs it. Each part arrives when a connectCore phase in [`planning.md`](../Features/connectCore/planning.md) first gains from it, and is used on that phase straight away.

| When | Factory part | Why then |
|---|---|---|
| **Now** (before phase 2b continues) | Stage 0 CI repair with SQL Server; `verify` skill and Stop hook; one read-only `reviewer` agent on Sonnet | Every phase gains from them, and they cost little usage |
| **Phases 2b and 3** | Use the above on every phase. No other agent files yet | Proves the gate on low-risk work |
| **Before phase 4** (Orders and allocation) | GitHub Pro and branch protection that requires CI; `test-author` (or QA in a separate context); `tests/Scenarios` starting with double-booking under concurrent allocation; red lane, design first | Allocation is the first red-lane phase |
| **Before phase 5** (Handover, return) | Scenario: returned never equals available before QC release | The invariant is built in this phase |
| **Before phase 6** (Billing and ledgers) | Scenarios: deposit and rent on separate ledgers, settlement all-or-nothing, ledger reconciliation, tenant isolation, permissions, audit-log integrity | Money; never auto-merges |
| **After phase 7, before pilot shops** | Nightly report; `@claude` bug-fix Action; dependency and docs drift checks | Maintenance starts with real users |
| **Any time** the 5-hour limit blocks work more than twice a week, or two independent phases sit waiting | Max plan; parallel implementers; GitHub Issues as the queue | Section 5.6 |

Until then: `planning.md` stays the work queue; the green lane starts narrow (docs, formatting, changes that don't affect behaviour) and widens only on measured data; and an agent may implement red-lane work after you approve the design but never merges it. Don't add a separate factory documentation folder: the workflows are `02-feature-delivery.md`, `03-bug-fix.md` and their skills, and the policy is this page.

### 6.2 Stages

Each stage ends with a check you can see. Start the next stage only after the current one passes. Section 6.1 decides when each piece is actually built.

| Stage | Work | Done when |
|---|---|---|
| **0. Prerequisites** (1–2 days) | Decide GitHub Pro (section 8). Fix the 3 CI breakages. Add SQL Server to CI. Branch protection that requires CI (not reviews), auto-merge and branch auto-delete on `main` | A green `main` run with SQL-backed tests passing, not skipped |
| **1. Gates** (2–3 days) | `verify` skill and Stop hook. The six agent files. A `tests/Scenarios` project with the five invariants as failing or pending tests. Lane labels, and the CI check that works out the lane from the changed paths | One agent delivers phase 2b in a worktree; its PR passes all gates and the reviewer, and you approve it |
| **2. Queue** (1 week) | `planner` turns phases 2c and 3 into issues. On Pro, run background implementers one after another; 2–3 at once needs Max. `/ship` follows each PR. Auto-merge for green-lane PRs once branch protection enforces CI | 3 or more PRs merged in the week. Record your minutes per PR, CI rounds, and rework |
| **3. Triggers and maintenance** (2–3 days) | `@claude` GitHub Action with the subscription token. Nightly scheduled task for the report and drift checks. Optional `@codex review` | An issue labelled by you becomes a merged green-lane PR with no further typing |
| **4. Scale-up** (only after 2–3 weeks of stage 2–3 data, and on Max) | Move to Max first (section 5.6). Then, if dispatching is the bottleneck, pilot Archon on one queue. If review is the bottleneck, consider Team for Code Review and Approvals | The pilot beats stage 3 on human minutes per merged PR at the same defect rate |

**How we judge it:**

- human minutes per merged PR
- share of PRs merged without rework
- defects found after merge
- CI rounds per PR
- cost per merged PR

If a stage does not improve these, roll it back.

---

## 7. Costs

| Item | Cost | Needed for |
|---|---|---|
| Claude **Pro** (Decided) | $20/month | One implementer at a time, Pro-sized factory (section 5.6) |
| Claude **Max** | $100/month | Later: two or three agents in parallel without hitting limits |
| Claude **Ultra** (formerly Max 20x) | $200/month | Running agents all day; 10x Pro's weekly usage ([support](https://support.claude.com/en/articles/17728952-what-is-the-ultra-plan)) |
| GitHub Pro | $4/month | Branch protection and required checks on the private repository (confirm) |
| GitHub Actions minutes | Plan allowance; Windows minutes count double | CI plus the `@claude` Action |
| Optional: ChatGPT Plus | $20/month | `@codex review` second opinion |
| Optional: ultrareview | About $5–25 per run after 3 free runs | Red-lane PRs |
| Optional: Claude Team | $25/seat/month, 2-seat minimum, plus usage credits | Code Review, PR Steward and Claude Approvals |
| API key instead of a plan | Opus 5.5 at $4 input / $20 output per million tokens | Only for unattended headless runs beyond the plan |

---

## 8. Decisions for the product owner

1. **Claude plan: Decided 2026-12-12.** Stay on Pro and run the factory as in section 5.6. Move to Max when the trigger in section 5.6 is met.
2. **GitHub plan:** upgrade to Pro ($4) for branch protection on the private repository, or make the repository public (not recommended). Without it, nothing auto-merges and you click merge on every PR.
3. **Merge lanes:** accept the green/amber/red split in section 5.3, including the rule that the files decide the lane first, and auto-merge for the green lane once branch protection enforces CI.
4. **Branches:** accept short-lived agent branches that merge by lane, instead of everything on `main`. Your own direct work can stay on `main`.
5. **Second-vendor reviewer:** add `@codex review` now, or later.
6. **Start:** stage 0 first (CI repair), then stage 1 on phase 2b.

---

## 9. Not adopted, and why

- **No spec framework** (Spec Kit, BMAD, Kiro, OpenSpec): they would add a second spec tree and have no measured gain.
- **No third-party orchestrator now:** Claude Code covers the stages up to 3. Archon is the named upgrade path.
- **No agent teams for coding:** experimental, no worktree isolation, not available in the desktop app.
- **No level 5 "dark factory":** humans still approve money, tenancy and schema.
- **No unattended runs on native Windows outside a worktree:** the Bash sandbox needs WSL2. Use worktrees plus deny rules locally, and cloud sessions or WSL2 for anything unattended.

---

## 10. Sources

Checked 2026-12-12. Full notes with every citation: [orchestrators](./2026-12-12-agentic-software-factory/A-orchestrators.md), [vendor platforms](./2026-12-12-agentic-software-factory/B-vendor-platforms.md), [methods and evidence](./2026-12-12-agentic-software-factory/C-methods-evidence.md). The two ChatGPT reviews, kept for reference: [architecture plan](./2026-12-12-agentic-software-factory/D-chatgpt-architecture-plan.md), [critique](./2026-12-12-agentic-software-factory/E-chatgpt-critique.md). Key URLs below.

**Claude Code and Anthropic:**
- [agents overview](https://code.claude.com/docs/en/agents.md)
- [sub-agents](https://code.claude.com/docs/en/sub-agents.md)
- [agent view](https://code.claude.com/docs/en/agent-view.md)
- [workflows](https://code.claude.com/docs/en/workflows.md)
- [agent teams](https://code.claude.com/docs/en/agent-teams.md)
- [projects](https://code.claude.com/docs/en/claude-projects.md)
- [goal](https://code.claude.com/docs/en/goal.md)
- [skills](https://code.claude.com/docs/en/skills.md)
- [hooks](https://code.claude.com/docs/en/hooks.md)
- [auto mode](https://code.claude.com/docs/en/auto-mode-config.md)
- [sandboxing](https://code.claude.com/docs/en/sandboxing.md)
- [ship](https://code.claude.com/docs/en/ship-command.md)
- [code review (local)](https://code.claude.com/docs/en/code-review-local.md)
- [ultrareview](https://code.claude.com/docs/en/ultrareview.md)
- [claude-ship](https://code.claude.com/docs/en/claude-ship.md)
- [approvals](https://code.claude.com/docs/en/approvals.md)
- [GitHub Actions](https://code.claude.com/docs/en/github-actions.md)
- [routines](https://code.claude.com/docs/en/routines.md)
- [cloud environments](https://code.claude.com/docs/en/cloud-environments.md)
- [feature availability](https://code.claude.com/docs/en/feature-availability.md)
- [best practices](https://code.claude.com/docs/en/best-practices)
- [legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)
- Engineering posts:
  - [building effective agents](https://www.anthropic.com/engineering/building-effective-agents)
  - [multi-agent research](https://www.anthropic.com/engineering/multi-agent-research-system)
  - [long-running harnesses](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
  - [harness design](https://www.anthropic.com/engineering/harness-design-long-running-apps)
  - [C compiler](https://www.anthropic.com/engineering/building-c-compiler)
  - [auto mode](https://www.anthropic.com/engineering/claude-code-auto-mode)
  - [how we contain Claude](https://www.anthropic.com/engineering/how-we-contain-claude)
  - [redesigning source control](https://www.anthropic.com/engineering/redesigning-source-control)
  - [demystifying evals](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)

**Orchestrators:**
- [Archon](https://github.com/coleam00/Archon)
- [Orchestrator.inc](https://orchestrator.inc/)
- [Paperclip](https://github.com/paperclipai/paperclip) and its [Claude Code adapter](https://docs.paperclip.ing/reference/adapters/claude-code/)
- [Gas Town essay](https://yegge.ai/essays/the-shape-of-things-to-come/)
- [OpenAI Symphony](https://github.com/openai/symphony)
- [Vibe Kanban shutdown](https://www.vibekanban.com/blog/shutdown)
- [awesome-agent-orchestrators](https://github.com/andyrewlee/awesome-agent-orchestrators)

**Methods:**
- [Superpowers](https://github.com/obra/superpowers)
- [Spec Kit](https://github.com/github/spec-kit)
- [BMAD Method](https://github.com/bmad-code-org/BMAD-METHOD)
- [OpenSpec](https://github.com/Fission-AI/OpenSpec)
- [Kiro specs](https://kiro.dev/docs/specs/)
- [Böckeler on SDD tools](https://martinfowler.com/articles/exploring-gen-ai/sdd-3-tools.html)
- [ESEM 2026 study](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ESEM.2026.84)

**Factory reports:**
- [StrongDM](https://factory.strongdm.ai/)
- [Dan Shapiro's five levels](https://www.danshapiro.com/blog/2026/01/the-five-levels-from-spicy-autocomplete-to-the-software-factory/)
- [OpenAI harness engineering](https://openai.com/index/harness-engineering/)
- [Stripe Minions](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents)
- [Spotify, part 3](https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3)
- [Cursor, scaling agents](https://cursor.com/blog/scaling-agents)
- [Ralph](https://ghuntley.com/ralph/)

**Evidence and risks:**
- [METR uplift update](https://metr.substack.com/p/2026-02-24-uplift-update)
- [DORA 2025](https://cloud.google.com/blog/products/ai-machine-learning/announcing-the-2025-dora-report)
- [Faros AI](https://www.faros.ai/research/ai-acceleration-whiplash)
- [ImpossibleBench](https://arxiv.org/abs/2510.20270)
- [CSA prompt-injection note](https://labs.cloudsecurityalliance.org/research/csa-research-note-ai-coding-agent-ci-prompt-injection-202608/)
- [lethal trifecta](https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/)

**Other vendors:**
- [Codex on GitHub](https://learn.chatgpt.com/docs/third-party/github.md)
- [Copilot coding agent](https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent)
- [third-party agents on GitHub](https://docs.github.com/en/copilot/concepts/agents/about-third-party-agents)

---

## Team notes

_Add your name, date, and the correction._
