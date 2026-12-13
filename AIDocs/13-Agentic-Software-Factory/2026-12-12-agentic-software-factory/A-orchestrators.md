# A. Orchestrators and control planes for AI coding agents

Checked 2026-12-12. Stars, push dates, licenses and open-issue counts come from `gh api repos/OWNER/NAME` on that date. GitHub's `open_issues_count` includes open PRs. Release dates come from `gh api repos/.../releases`. A claim with no URL comes from that repo's README, read through `gh api .../readme`. **(secondary)** marks a claim that comes only from a blog, news item or social post.

Who this is for: one founder on Windows 10 with PowerShell, using the Claude Code desktop app with Opus, on a repo that already has CLAUDE.md, about 70 skills, verify commands and git worktrees. The goal is several agents doing spec → dev → review → test with little human touch, without writing a custom orchestrator.

## Summary table

| Name | Type | Runtimes | Isolation | Windows | License | Stars | Last release | Verdict |
|---|---|---|---|---|---|---|---|---|
| **Paperclip** | Self-hosted "AI company" control plane: org chart, tickets, heartbeats, budgets | Claude Code, Codex, Gemini, Cursor, OpenCode, Pi, Hermes, Grok, Kimi, OpenClaw, HTTP/process | Git worktree per issue; optional cloud sandboxes | Native is buggy (many open Win bugs); use Docker/WSL2 | MIT | 121,154 | v2026.1207.0, 2026-12-08 | Powerful but heavy; trial in Docker only |
| **Archon** (coleam00) | YAML workflow "factory builder" with an SDLC pack (issue → merged PR) | Claude Code, Codex, Pi | Worktree per run | Native PowerShell installer; active Windows fixes | MIT | 24,100 | v0.19.0, 2026-12-10 | **Best fit** (pre-1.0) |
| **Orchestrator.inc** (formerly Composio Agent Orchestrator, "AO") | Desktop app plus CLI: orchestrator agent, workers, reviewer agent, CI loop | Claude Code, Codex and 35+ more | Worktree per worker; paid cloud | Native Windows .exe | Apache-2.0 | 15,767 | v0.15.10, 2026-12-06 | **Strong fit** |
| **Multica** | Team board where agents are assignees; cloud or self-host | Claude Code, Codex, Cursor, Copilot, OpenCode, Antigravity, etc. | Daemon on your machine | Desktop for Windows plus PowerShell installer | Modified Apache-2.0 ("Multica License") | 60,170 | v0.15.0, 2026-12-11 | Good later, when there is a team |
| **Orca** (stablyai) | Agent IDE plus "bots" triggered from GitHub, Linear or Slack | Claude Code, Codex, Grok, etc. | Worktrees, SSH, cloud VM | Windows build | MIT | 175,724 | v1.4.306, 2026-12-11 | Good parallel cockpit |
| **Gas Town / Gas City / Beads** | Gas Town: Mayor + polecats + refinery merge queue. Gas City: platform for formulas | Claude Code (default), Codex, Gemini, Copilot | tmux + worktrees; Dolt-backed beads | WSL for the full workflow | MIT | 19,080 / 1,647 / 29,589 | GT v1.2.1 2026-06-06; GC v1.5.2 2026-12-10; bd v1.4.0 2026-12-10 | Avoid |
| **Ruflo** (formerly Claude Flow) | Claude Code "meta-harness": 98 agents, swarms, MCP | Claude Code, Codex, MCP clients | None of its own | `npx` works in PowerShell | MIT | 84,119 | v3.87.0, 2026-12-11 | Avoid |
| **Vibe Kanban** | Kanban plus workspaces plus PRs | 10+ CLIs | Worktree | Yes | Apache-2.0 | 28,976 | 2026-12-05 | Avoid (company shut down) |
| **Claude Squad** | tmux TUI for sessions | Claude Code, Codex, Gemini, Aider | tmux + worktree | No (open bug #275) | AGPL-3.0 | 8,966 | v1.0.20, 2026-08-20 | Avoid on Windows |
| **Conductor** | Mac desktop app for parallel agents | Claude Code, Codex, Cursor | Workspaces | Mac only | Proprietary | n/a | 0.105.x | Not possible on Windows |
| **Nimbalyst** (formerly Crystal) | Visual workspace plus session kanban | Claude Code, Codex, OpenCode | Worktree | Windows 10+ .exe | MIT | 2,172 | v0.85.2, 2026-12-07 | Fine parallel GUI, no factory |
| **Sculptor** (Imbue) | Parallel-agent desktop app | Claude Code, Pi, any terminal agent | Worktree; experimental container | Mac/Linux only | MIT | 290 | v0.50.0, 2026-11-16 | No Windows |
| **Emdash Classic** | Parallel-agent desktop app | Claude Code, Codex, Cursor, 9+ | Worktree / SSH | Windows installer | Apache-2.0 | 6,370 | v1.2.19, 2026-12-10 | Fine parallel GUI |
| **Paradev** (formerly Superset) | Parallel-agent IDE, cloud workspaces | Claude Code, Codex, OpenCode, Gemini | Worktree / cloud | "Windows: not yet available" | MIT | 17,364 | desktop-v2.0.16, 2026-12-08 | No Windows |
| **Aperant** (formerly Auto-Claude) | Kanban plus QA loop desktop | Claude Code | Worktree | Windows .exe | AGPL-3.0 | 14,628 | v2.7.6 stable, 2026-02-20 | Avoid (being rebuilt) |
| **Maestro** (RunMaestro) | Desktop command center, Auto Run | Claude Code, Codex, OpenCode, Droid | Worktree | Cross-platform | AGPL-3.0 | 3,678 | v1.0.4, 2026-11-21 | Niche |
| **OpenAI Symphony** | Spec plus Elixir reference: Linear → isolated runs → PRs | Codex | Per-issue workspace | Not stated | Apache-2.0 | 28,386 | v0.0.3, 2026-09-15 | Avoid (you build it yourself) |
| **Cline Kanban** | Local web board for CLI agents | Cline, Claude Code, Codex, OpenCode | Worktree per card | Node app | Apache-2.0 | 1,401 | research preview | Watch |
| **Kilo Agent Manager** | Kanban inside the Kilo IDE plus cloud agents | Kilo agent | Worktree | VS Code | MIT | 28,283 (kilocode) | v7.8.44, 2026-12-06 | Uses Kilo's agent, not Claude Code |
| **OpenHands Agent Canvas** | Self-hosted control center plus automations | OpenHands, Claude Code, Codex, Gemini, ACP | Local / Docker / VM | PowerShell supported; Docker per run needs WSL2 | MIT | 95,374 | v1.53.0, 2026-12-11 | Credible alternative to Paperclip |
| **Mastra Factory** | Issue → plan → build → review → PR boards | Mastra's own `code-agent` | Cloud sandboxes | Not stated | Apache-2.0 (pkg 0.35.0-alpha) | 30,152 (monorepo) | alpha | Avoid (not Claude Code) |
| **oh-my-claudecode** | Claude Code plugin: `/team`, `/autopilot`, Ralph | Claude Code (+ Codex/Gemini tmux workers) | In-session / tmux | Partial (some modes Linux-only) | MIT | 41,327 | v5.8.10, 2026-12-01 | Optional add-on |
| **Ralph loops** | Loop one agent until the PRD is done | Claude Code | None | Varies | MIT | 22k (snarktank) / 9.8k (frankbria) | — | Use as a pattern only |
| **Claude Code agent teams** (baseline) | Native lead + teammates, shared task list | Claude Code | Same checkout | Yes (in-process mode) | Proprietary | — | experimental | The baseline to beat |

---

## Paperclip (deep dive)

- **What it is:** "a Node.js server and React UI that orchestrates a team of AI agents to run a business." It "looks like a task manager. Under the hood: org charts, budgets, governance." Repo created 2026-03-02. https://github.com/paperclipai/paperclip
- **Coordination:** agents have roles, titles, reporting lines and budgets (CEO, CTO, engineers). Issues have atomic checkout with execution locks, blocker dependencies and goal ancestry. A DB-backed **heartbeat** wake queue checks budgets, resolves the workspace, injects secrets and loads skills before calling the adapter. Routines run on cron or webhook. Execution policies set review/approval stages (for example engineer → reviewer → done). There are hire and strategy approvals and budget hard stops, but "Enforcement uses recorded spend; usage reporting and in-flight work can delay a stop." (README)
- **Runtimes:** `claude_local`, `codex_local`, `gemini_local`, Cursor, OpenCode, Pi, Hermes, Grok, Kimi, OpenClaw gateway, process, HTTP. https://docs.paperclip.ing/reference/adapters/overview/
- **How it drives Claude Code:** headless `--print`. `dangerouslySkipPermissions` **defaults to true**; turning it off makes tools that need approval "fail silently". The default engine is ACP (`approve-all` → `bypassPermissions`). Sessions resume per heartbeat when the cwd matches. Skills are injected through `--add-dir` symlinks. Auth is `ANTHROPIC_API_KEY`, Bedrock or "Claude subscription login". https://docs.paperclip.ing/reference/adapters/claude-code/
- **Isolation:** `workspaceStrategy: git_worktree`, one worktree per issue, with branches named after the issue (for example `PAP-1802-workspace`). Cloud sandboxes are supported (e2b, Daytona, Modal, Cloudflare, Kubernetes). https://docs.paperclip.ing/how-to/connect-agent-to-github
- **GitHub flow:** the agent's AGENTS.md tells it to push and run `gh pr create`, then move the issue to `in_review`. "a human or a senior agent merges." A managed GitHub connection syncs PR status by webhook. It does **not** sync GitHub Issues; bring-your-own ticket system is still on the roadmap. There is also a separate GitHub Code Review Bot app. https://docs.paperclip.ing/how-to/connect-agent-to-github, https://docs.paperclip.ing/connectors/
- **Windows:** the install docs never mention Windows, and the Paperclip Runner default is "macOS and on Linux x64/ARM64" (adapter overview). There are many open native-Windows bugs, for example #24272 (2026-12-09) Claude subscription sign-in ends immediately on native Windows, #23663 sign-in calls `claude login` (removed in Claude Code 2.1.x), #21834 the PTY bridge needs POSIX `termios`, #24170 runs stuck "running" forever on win32, #20556 long Git paths, and #20397 embedded Postgres dying. A native-Windows PR (#18142) has been open since 2026-10-29. The Docker image bundles the Claude, Codex and OpenCode CLIs and Python for subscription sign-in (doc/DOCKER.md). **Practical answer: run it in Docker Desktop/WSL2, not natively.**
- **Maturity:** 121k stars, 20k forks; "over 2,700" merged PRs; a calendar-versioned release every 1–2 weeks (v2026.1001 → v2026.1207). Open: **4,216 issues + 2,381 PRs**. Telemetry is on by default (`PAPERCLIP_TELEMETRY_DISABLED=1` turns it off). Paperclip Cloud is waitlist only. Needs Node 24.11+.
- **Cost:** the software is free; you pay for every agent run. **(secondary)** Reviews report token burn from agents "checking in" with each other and estimate $20–200/month per active agent. https://www.eesel.ai/blog/paperclip-ai-review, https://fast.io/resources/paperclip-ai-review-2026/
- **Criticism:** built around running a business from goals, not a software delivery pipeline. Heavyweight (Postgres, runner, plugins). Skip-permissions is the default. Windows is second-class. The issue backlog is huge. Subscription policy (see Cross-cutting note 1) matters because it drives `claude -p`.
- **Fit:** it can run a "dev + reviewer + QA" org chart and has real budgets and approvals. For one founder it adds a whole company-modelling layer, and it fights Windows. Try it in Docker for a week before committing to it.

## Archon (coleam00/Archon)

- **What it is:** "a factory builder. You describe how work should get done as YAML workflows." The bundled SDLC pack "takes an issue to a merged pull request."
- **Coordination:** a workflow is a graph of nodes (agent prompt, bash, script, loop `until_bash: <test cmd>`, approval, child workflow). Queues: `archon-intake` triages issues; `archon-build-queue` plans, implements, reviews "through specialist lenses", fixes and waits for CI; `archon-merge-queue` merges only when the review verdict and CI at the head commit are clean. Unclear scope or schema changes come back as one "attention item" with a recommendation. That maps directly to the CLAUDE.md rule "ask when a choice changes schema".
- **Runtimes:** Claude Code, Codex and Pi "through their own CLIs and SDKs, with the accounts and project guidance you already have", so the repo's CLAUDE.md and skills are reused.
- **Isolation:** "Repository runs get their own git worktree by default."
- **Gates and audit:** approval gates, an event log, a transcript and per-run cost, stored in SQLite or Postgres.
- **GitHub:** forge plugin `forge-github`, webhooks and triggers. Slack is optional.
- **Windows:** `irm https://archon.diy/install.ps1 | iex`. Open issues show active Windows hardening (Job Objects #7039, Task Scheduler timers #6088/#6735, unquoted path vars in bash nodes #6675). Usable, with rough edges in scheduled runs.
- **Maturity:** 24.1k stars; v0.16 → v0.19 between 2026-11-27 and 2026-12-10; 275 open issues. Self-hosting claim: "of the 524 pull requests merged … between 1 and 19 October 2026, Archon runs built 363." Telemetry is anonymous and can be turned off.
- **Cost:** free; you pay only for agent usage.
- **Criticism:** pre-1.0 with fast churn. The workflow YAML is still configuration you own, though it is far less than a custom orchestrator. Bash nodes on Windows need care.
- **Fit:** the closest match to "spec → dev → review → test → PR with little human touch, reusing my Claude Code setup, on Windows".

## Orchestrator.inc (formerly Composio Agent Orchestrator)

- The `ComposioHQ/agent-orchestrator` URL now redirects to `OrchestratorInc/agent-orchestrator` (gh API). **(secondary)** It was open-sourced by Composio in Feb 2026 and spun out by mid-2026. https://www.marktechpost.com/2026/02/23/composio-open-sources-agent-orchestrator-to-help-ai-developers-build-scalable-multi-agent-workflows-beyond-the-traditional-react-loops/
- **Coordination:** a project's main agent "plans the work, starts a worker for each piece in its own worktree". Kanban lanes: Working / Needs you / In review / Ready to merge. "Failed checks, review comments, and merge conflicts go back to the worker that owns the branch." An optional reviewer agent reads each PR first.
- **Runtimes:** Claude Code, Codex, Copilot and 35+ more, with an agent and model chosen per task.
- **Windows:** native `agent-orchestrator-win32-x64.exe`; open issues show active Windows polish (#9905, #10520, #9583).
- **Cost:** Free ($0: unlimited local agents, orchestrator, workers, PR reviews, 2 devices). Starter $20/month, Pro $40/month for cloud agents. https://orchestrator.inc/
- **Maturity:** 15.8k stars; nightlies daily; v0.15.10 on 2026-12-06; 1,852 open issues + PRs.
- **Fit:** the best GUI-first option on Windows for the PR → CI → review-feedback loop. It is weaker than Archon at encoding a fixed, gated process.

## Multica

- A shared board where agents are assignees; "nothing ships without a human saying so." Squads with a leader routing work, autopilots on cron, review gates, per-run cost analytics, execution logs, and steering a running agent. GitHub, GitLab, Gitea and Forgejo are supported.
- Desktop for macOS, Windows and Linux; self-host through Docker or Helm; PowerShell installer.
- The license is Apache-2.0 plus extra conditions: no hosted service for third parties without a commercial license. Internal self-host use is free.
- 60k stars, v0.15.0 on 2026-12-11, 2,395 open issues + PRs. Windows bugs are mostly cosmetic (#9446 console pop-ups, #8630 UAC prompts for the Codex sandbox).
- Its own README says it is "probably not what you need" for "one developer running a few agents side by side".
- **Fit:** revisit when the team grows.

## Orca (stablyai)

- An agent IDE with parallel worktrees, diff annotation and PR drafting, plus **bots**: mention one on a GitHub or Linear issue or PR, or let a failed check start it, and it returns "a tested pull request". It "runs on the subscription you already pay for." Bot hosts are "Your Mac, a Linux box you pair, or your own cloud", which does not say Windows. https://orca.dev/bots
- MIT; Windows build; 175.7k stars; v1.4.306 on 2026-12-11. Open issues + PRs: 12,495.
- **Fit:** a good cockpit for supervising parallel sessions. The bot host on Windows is unconfirmed.

## Gas Town, Gas City, Beads (gastownhall)

- **Gas Town:** the Mayor (coordinator), polecats (workers), Witness/Deacon (watchdogs), a Refinery (Bors-style merge queue) and convoys of beads. It needs tmux, Dolt and Go. "For full tmux-backed workflows on Windows, use WSL." Last release v1.2.1 (2026-06-06); last commit 2026-11-12, which was security bumps only.
- **Gas City:** "the open-source platform for building software factories". Formulas such as `build-basic` plan, review, implement, review and open a PR. Its README quickstart covers macOS/Linux with Homebrew. v1.5.2 on 2026-12-10.
- Yegge himself: Gas Town "effectively burned down"; he now advises building a bespoke harness rather than adopting a framework. https://yegge.ai/essays/the-shape-of-things-to-come/ (Aug 2026), quoted at https://simonwillison.net/2026/Aug/4/steve-yegge/
- **(secondary)** Every's review of Gas City: "Learn from the ideas. Skip the toolkit for now"; a six-step job costs about 6 times a single session. https://every.to/context-window/inside-the-100-agent-software-factory
- **Beads** (`bd`, Dolt-backed graph issue tracker for agents) supports Windows and is actively released (v1.4.0). It is useful on its own as agent memory, but it is CLI-only for humans.
- **Verdict:** avoid. This is exactly the bespoke-tooling trap the founder already fell into.

## Ruflo (formerly Claude Flow, ruvnet)

- "An agent meta-harness for Claude Code and Codex." `npx ruflo init` writes `.claude/`, `.claude-flow/`, CLAUDE.md, hooks, a daemon and 98 agents into the repo. It would collide with the existing CLAUDE.md and 70 skills.
- MIT, 84k stars, a release almost daily (v3.87.0). The README carries heavy upsell for ruOS/ruPro.
- **(secondary)** A community audit claims most of the 300+ MCP tools are stubs and that "hive-mind" amounts to spawning `claude` with a big prompt. https://gist.icoder.workers.dev/roman-rr/ed603b676af019b8740423d2bb8e4bf6 A user issue reports that the README and docs disagree on install commands. https://github.com/ruvnet/ruflo/issues/1744
- **Verdict:** avoid. High hype-to-substance risk, and it is invasive to the repo.

## Parallel-session GUIs (Vibe Kanban, Claude Squad, Conductor, Nimbalyst, Sculptor, Emdash, Paradev, Aperant, Maestro)

These run N agents in N worktrees with diff review and PR buttons. None of them runs a spec → review → test pipeline unattended.
- **Vibe Kanban:** README banner says "Vibe Kanban is sunsetting." bloop announced its shutdown on 2026-04-10; the project continues as community open source. https://www.vibekanban.com/blog/shutdown
- **Claude Squad:** needs tmux; the Windows binary fails because `creack/pty` is unsupported (#275, open). AGPL.
- **Conductor:** "Run parallel coding agents on your Mac." https://www.conductor.build/ **(secondary)** A Nov 2026 wind-down scare was walked back on 2026-11-12. https://zeli.app/story/50473888
- **Nimbalyst** (Crystal renamed; stravu/crystal says "Crystal is now Nimbalyst"): Windows 10+, MIT, session kanban, active (v0.85.2).
- **Sculptor:** "experimental research preview"; Mac and Linux downloads only.
- **Emdash Classic:** Windows installer; ingests issues from GitHub, Linear and Jira; PRs and CI checks; YC W26.
- **Paradev** (Superset renamed, same repo ID per jellydn list): "Windows: not yet available"; automations need the Pro plan.
- **Aperant** (Auto-Claude renamed): "rebuilding the entire app from the ground up for Aperant 3.0"; "Pull requests are paused"; last stable v2.7.6 (2026-02-20).
- **Maestro:** AGPL; Auto Run of spec documents; cross-platform.

## OpenAI Symphony

- It polls a tracker (Linear in the demo), creates per-issue workspaces, runs Codex and ends at a "Human Review" handoff. "a low-key engineering preview for testing in trusted environments." The recommended path is "Tell your favorite coding agent to build Symphony … according to the following spec", which is the opposite of "no custom orchestrator". Last push 2026-09-15; issues are disabled. https://github.com/openai/symphony
- **Verdict:** avoid. Read SPEC.md for ideas only.

## Cline Kanban and Kilo Agent Manager

- **Cline Kanban:** each card is a live agent task in its own worktree and terminal; it supports Cline, Claude Code, Codex and OpenCode; the docs call it a research preview. https://docs.cline.bot/kanban/overview Repo: 1.4k stars, last push 2026-11-13.
- **Kilo Agent Manager:** To Do / Doing / Done kanban; one worktree per card; built around Kilo's own agent; cloud agents are in beta. https://kilo.ai/docs/automate/agent-manager
- **Verdict:** neither is a reason to leave Claude Code.

## OpenHands (now "Agent Canvas")

- "The self-hosted developer control center for coding agents and automations." It runs the OpenHands agent or Claude Code, Codex, Gemini, Pi and OpenCode over ACP. Automations run on a schedule or on GitHub, Linear or Slack webhooks. Agents can run locally, in Docker per conversation, or on VMs. Windows PowerShell quickstart (README.windows.md); Docker-per-run on Windows needs WSL2.
- MIT, 95k stars, v1.53.0 on 2026-12-11.
- **Fit:** a credible self-hosted always-on runner. It has no built-in PM/dev/QA pipeline, so you script the automations.

## Mastra Factory

- "turns issues into plans, implementations, and reviewed pull requests". Intake, Work and Review boards, with plan approval and PR review by a human. Sandboxes are cloud by default; self-host with `--no-platform`. https://factory.mastra.ai/
- Runner agents are limited to Mastra's own `code-agent` ("any agent but `code-agent`" is refused, per mastracode/factory/README.md). Package `@mastra/factory` 0.35.0-alpha.4, Apache-2.0.
- **Verdict:** avoid for now. It does not use Claude Code or the repo's skills.

## Claude Code native (baseline, not an orchestrator)

- Agent teams are "experimental and disabled by default", need an interactive session (none in `-p`), and have known limits on resume, task-status lag and one team per session. Hooks (`TaskCompleted`, `TeammateIdle`) can enforce quality gates such as running the verify commands. https://code.claude.com/docs/en/agent-teams
- Combined with the desktop app's worktree sessions and `anthropics/claude-code-action` (10k stars, active), this is the zero-new-tool baseline that the options above must beat.

## Others seen (not evaluated deeply)

- **Ralph tooling:** snarktank/ralph (22k, last push 2026-02), frankbria/ralph-claude-code (9.8k, active), ralphex, ralph-orchestrator. Use the loop pattern, not a product.
- **ccpm** (PRD → epic → GitHub Issues → parallel worktrees, now an Agent Skill; MIT, 8.5k): lightweight and fits the repo's skills approach.
- **T3 Code** (97k, MIT, winget): session control UI.
- **HumanLayer** (Pro $100/user/month, macOS desktop).
- **Tencent LoopForge** (6.7k, MIT, Docker sandboxes, roles, approval gates).
- **SuperPlane** (10k, Apache + EE).
- **block/buzz** (38k).
- **awslabs/cli-agent-orchestrator** (tmux).
- **github/gh-aw** (Markdown → Actions agent workflows).
- **cyrus** (Linear/GitHub → worktree per issue).
- Directories: https://github.com/andyrewlee/awesome-agent-orchestrators, https://github.com/jellydn/awesome-ai-agent-orchestrators (curated with a 1k-star floor, verified 2026-11-16).

## Cross-cutting notes

1. **Claude subscription vs orchestrators.** Anthropic: "Advertised usage limits for Pro, Max, and Ultra plans assume ordinary, individual usage of Claude Code and the Agent SDK." Third parties may not route Claude.ai credentials, but an end user may sign in to "the unmodified Claude Code binary with their own Claude subscription". https://code.claude.com/docs/en/legal-and-compliance **(secondary)** Reports say headless `claude -p` and SDK use moved to a separate credit pool from 2026-06-15. https://venturebeat.com/ai/anthropic-reinstates-openclaw-and-third-party-agent-usage-on-claude-subscriptions-with-a-catch/ Any 24/7 factory (Paperclip, Archon, AO) will hit plan limits or need an API key. Budget for that.
2. **Permissions.** Most orchestrators run Claude Code with skip-permissions (Paperclip by default). Run them in a worktree or container, and never give them production credentials.
3. **Windows.** Native-first: Archon, Orchestrator.inc, Multica, Nimbalyst, Emdash, T3 Code. WSL or Docker only: Gas Town, Paperclip (in practice), Claude Squad. Not available: Conductor, Sculptor, Paradev.

## Top 3 for our case and why

1. **Archon.** It encodes the whole spec → plan → implement-until-tests-pass → specialist review → CI → approval → PR → merge-queue process as YAML, and drives the existing Claude Code login, CLAUDE.md and skills. It has a worktree per run, cost per run, attention items for schema or scope decisions, and a native PowerShell installer. It is the least new tooling for the most "factory". Risks: pre-1.0, and Windows scheduled-trigger bugs.
2. **Orchestrator.inc.** A native Windows desktop app; free locally. An orchestrator splits work across worktree workers, an optional reviewer agent checks each PR, and CI failures and review comments loop back automatically. It works well alongside Archon as the cockpit, or alone if a GUI matters more than a fixed process.
3. **Paperclip, in Docker, trial only.** The richest control plane (roles, heartbeats, budgets with hard stops, approvals, routines for later maintenance), and the most popular option. Run it under Docker/WSL2 because native Windows is broken in several ways. Adopt it only if the company-style org chart, budgets and recurring maintenance routines prove worth the overhead.

Baseline to compare against: Claude Code agent teams, the desktop app's worktree sessions and claude-code-action, with no new tool.

## Avoid and why

- **Gas Town / Gas City:** WSL plus tmux plus Dolt; its creator says it "burned down" and recommends bespoke harnesses; reviewers say skip the toolkit.
- **Ruflo:** invasive `init` that would overwrite CLAUDE.md and `.claude`; disputed feature reality; upsell-heavy.
- **Vibe Kanban:** its company shut down; it is community-maintained now.
- **Claude Squad:** no Windows (tmux and pty).
- **Conductor, Sculptor, Paradev:** no Windows build.
- **Aperant (Auto-Claude):** mid-rebuild, PRs paused, stale stable release.
- **OpenAI Symphony:** a spec you implement yourself, Codex and Linear centric.
- **Mastra Factory:** alpha, and it uses its own agent instead of Claude Code.
- **Kilo / Cline boards:** built around a different agent; preview status.
