# B. Vendor platforms for autonomous / parallel coding agents

Checked 2026-12-12. Sources: Claude Code docs at code.claude.com/docs (pulled as markdown, latest changelog entry v2.1.345 dated 2026-12-10); Claude Platform docs; Codex docs at learn.chatgpt.com (developers.openai.com/codex now redirects there); GitHub docs. Anything taken only from search snippets or blogs is marked **(secondary)**. Anything not checked in this pass is marked **(not verified this pass)**. The pass was cut short by a usage limit.

Context for fit: a solo founder on Windows 10 and PowerShell; a .NET 10 monolith with SQL Server (one DB per tenant, DACPAC); an Expo app plus React+Vite sites; the Claude Code desktop app; code on GitHub; about 70 repo skills, CLAUDE.md and verify commands already in place.

## Summary table

| Platform | Where code runs | Parallel agents | GitHub flow | Review built in | Windows | Price (entry) | Verdict for us |
|---|---|---|---|---|---|---|---|
| **Claude Code** (CLI, desktop, web) | Local (worktrees); Anthropic cloud VM (Ubuntu, Docker, 4 vCPU/16 GB); or self-hosted runner (Team/Ent) | Subagents (>=20 per session), agent view (`claude --bg`), dynamic workflows (16 concurrent by default, up to 1,000 agents per run), agent teams (experimental), Projects (cloud threads) | @claude via GitHub Action; cloud auto-fix on PRs; scheduled tasks with GitHub triggers; Claude Ship (Code Review, PR Steward, Approvals; Team/Ent) | `/code-review` (any plan), ultrareview ($5-25 per run after 3 free), Code Review (Team/Ent, usage credits) | Native (Git Bash or PowerShell); no Bash sandbox except in WSL2 | Pro / Max $100 / Ultra $200 per month; Team $25 or $20 annual per seat, min 2 | **Best fit.** Already in use; covers plan → code → test → review → PR natively |
| **OpenAI Codex** (ChatGPT app, CLI, IDE, Cloud) | Local (worktrees, Windows sandbox); cloud VM (Plus 2 vCPU/8 GiB, Pro/Business 4/16) | Subagents (custom agents in `.codex/agents/*.toml`); parallel chats and worktrees in the app | `@codex review` (auto review, P0/P1 only); `@codex <task>` starts a legacy cloud task; `openai/codex-action@v1` | Yes, GitHub GA; Security Review in preview | Native app (PowerShell + Windows sandbox) or WSL2 | Plus $20, Pro from $100, Business $20 or $25 per user | Strong second opinion; useful as an extra PR reviewer, not as a replacement |
| **GitHub Copilot coding agent + Agent HQ** | GitHub Actions runner, a cloud sandbox, or a custom env | One PR per task; many tasks at once; third-party Claude/Codex agents | Assign issue → draft PR → @mention to iterate; "Watch and fix" Agent Merge | Copilot code review | Actions-based (Linux by default) | Bills Actions minutes + AI credits (premium requests earlier) | Cheap way to run Claude from GitHub issues; Claude/Codex agents still public preview |
| Cursor cloud agents / Bugbot | Cursor cloud VMs | Yes | PRs, Bugbot review | Bugbot | Yes (IDE) | Paid tiers | Not verified this pass. A second IDE is a poor fit |
| Google Jules | Google cloud VM | Yes | Issue → PR | Partial | Web | Free tier and paid | Not verified this pass |
| Devin (Cognition) | Devin cloud VM | Yes | Slack/issue → PR, Devin Review | Yes | Web | Paid ACUs | Not verified this pass. Costly for a solo founder |
| Factory.ai Droids | Local + cloud | Yes | Issue → PR | Yes | CLI | Paid | Not verified this pass |
| Amp (Sourcegraph) | Local CLI/IDE | Subagents | Manual | Partial | Yes | Usage-based | Not verified this pass |
| Kiro (AWS) + autonomous agent | Local IDE + AWS cloud agent | Yes | Spec → tasks → PR | Partial | Yes | Paid tiers | Not verified this pass. Its spec-driven flow overlaps our design.md / planning.md |

---

## 1. Anthropic / Claude Code: capability inventory

### 1.1 Parallel and multi-agent options (overview: https://code.claude.com/docs/en/agents.md)
The docs list five ways to run work in parallel: subagents, agent view, agent teams, dynamic workflows and Projects. Three supporting tools sit alongside them: worktrees, cross-session messaging and the `/batch` skill, which splits one change across 5-30 worktree-isolated subagents. https://code.claude.com/docs/en/agents.md

**Subagents (GA)**. https://code.claude.com/docs/en/sub-agents.md
- Each subagent is a Markdown file with YAML frontmatter. Locations, highest priority first: managed settings > `--agents` JSON flag > `.claude/agents/` (project) > `~/.claude/agents/` (user) > plugin `agents/`.
- Frontmatter keys: `name`, `description` (both required), `tools`, `disallowedTools`, `model` (`sonnet|opus|haiku|fable|inherit|<id>`), `permissionMode` (`default|acceptEdits|auto|dontAsk|bypassPermissions|plan`), `maxTurns`, `autoCompactWindow`, `skills` (preload), `mcpServers`, `hooks`, `memory` (`user|project|local` → `.claude/agent-memory/<name>/`), `background`, `omitClaudeMd`, `effort`, `isolation: worktree`, `color`, `initialPrompt`, `experimental.cacheTtl`.
- Subagents can nest up to 3 layers by default (`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH`). At least 20 can run at once (`CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`). Custom subagents start in the background by default. `/subtask` starts a fork; `/tasks` lists background work.
- `claude --agent <name>` runs a subagent definition as the main agent of a session.

**Agent view (research preview)**. https://code.claude.com/docs/en/agent-view.md
- `claude agents` opens one screen for all background sessions. `claude --bg "task"` (or `--agent X --bg`) dispatches one. `claude agents --json` reads session state from scripts.
- A supervisor process keeps sessions alive after the terminal closes. State lives in `~/.claude/jobs/<id>/`; `claude daemon status` reports on it. The changelog carries Windows fixes (v2.1.195, v2.1.248, v2.1.257), so it runs on Windows.
- Each background session moves into its own worktree under `.claude/worktrees/` before editing. It commits and pushes, may open a **draft PR**, and never pushes to main, force-pushes or merges. Each row shows a PR status label (yellow, green, purple). Turn isolation off with `worktree.bgIsolation: "none"`.

**Agent teams (experimental, off by default)**. https://code.claude.com/docs/en/agent-teams.md
- Enable with `"env": {"CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1"}`. A lead session runs teammates that share a task list and a mailbox (`~/.claude/teams/{team}/`, `~/.claude/tasks/{team}/`).
- Quality-gate hooks: `TeammateIdle`, `TaskCreated`, `TaskCompleted`; exit code 2 blocks and sends feedback.
- Limits: CLI only (not Desktop, not `-p`/SDK); one team per session; no nesting; no resume for in-process teammates; teammates are **not** isolated in worktrees, so partition files between them. Split panes need tmux or iTerm2. https://code.claude.com/docs/en/desktop.md (what's not available in Desktop)

**Dynamic workflows (all paid plans; on Pro, switch on in `/config`)**. https://code.claude.com/docs/en/workflows.md
- Claude writes a JavaScript script and a runtime runs many subagents from it in the background. Progress shows in `/workflows`. Save a run with `s` to `.claude/workflows/` (project) or `~/.claude/workflows/`; plugins can ship a `workflows/` folder. Saved workflows accept `args`.
- Limits: 16 concurrent agents by default (`CLAUDE_CODE_WORKFLOW_MAX_CONCURRENT_AGENTS`, 1-256), 1,000 `agent()` calls per run, no user input mid-run. Resume a failed or stopped run with `p` (v2.1.345).
- `workflowSizeGuideline` takes `small|medium|large|unrestricted`; the default is `small` on Pro. `/effort ultracode` (setting `ultracode`) has Claude plan a workflow for every substantive task, which costs more. Turn workflows off with `disableWorkflows`.
- Built-in workflow: `/deep-research`. Workflows work in the CLI, Desktop, IDE, `claude -p` and the SDK. For headless runs, allow them with the `Workflow` or `Workflow(<name>)` permission rule.

**Projects (public beta on Pro, Max, Ultra, Team, Enterprise; Pro/Max/Ultra roll out gradually behind a waitlist)**. https://code.claude.com/docs/en/claude-projects.md
- One coordinator conversation at claude.ai/code, in Desktop or on mobile (not the CLI) starts **cloud threads** in parallel. Each thread gets its own branch and opens a PR. Threads watch their PRs with auto-fix: they push fixes for CI failures and review comments.
- An Overview pane shows "Waiting on you" and "Ready for review". Project instructions and memory apply to every new thread. A thread can run **on your own computer** through Remote Control (`claude remote-control --spawn worktree`), which suits work that needs local SQL Server.
- Cloud threads load the repo's `CLAUDE.md`, `.claude/rules/`, skills, agents and commands. They do **not** load `.mcp.json`, `.claude/settings.json` hooks, permission rules or `env`; they run in auto mode. Concurrency is an instruction to Claude, not a hard cap. Projects need github.com, the Claude GitHub App and push access. A project belongs to one user. Usage draws on the plan, and idle threads that watch PRs wake up on new events.

**Worktrees**. https://code.claude.com/docs/en/worktrees.md
- Start with `claude --worktree` (`-w`). `.worktreeinclude` copies gitignored files into each worktree. `worktree.baseRef` sets the base branch. `WorktreeCreate` / `WorktreeRemove` hooks handle non-git setups. Desktop has a **Worktree** toggle plus settings for worktree location and branch prefix.

**Cross-session messaging (GA, native Windows from v2.1.234)**. Claude can message your other sessions on this machine, another machine or the cloud. Control what a session accepts with `crossSessionInbound` (`accept|refuse|...`). https://code.claude.com/docs/en/cross-session-messaging.md
**Desktop app**: parallel sessions in the sidebar, split view, a per-session worktree, side chats (`/btw`, Ctrl+;), a Background tasks pane, and "work across sessions" (Claude lists and messages Desktop sessions). Desktop has no agent teams and no scripting. https://code.claude.com/docs/en/desktop.md

### 1.2 Autonomy controls
- **Permission modes**: `default` (manual), `acceptEdits`, `plan`, `auto`, `dontAsk`, `bypassPermissions`. Set the start mode with `permissions.defaultMode`. https://code.claude.com/docs/en/permission-modes.md
- **Auto mode** is available on all plans and since v2.1.283 is the default start mode for interactive terminal and VS Code sessions. A classifier (Sonnet 5 by default, or a server-side review) blocks risky or out-of-scope actions and actions that follow hostile content. Configure it with `autoMode.environment` (trusted infrastructure), `autoMode.allow`, `autoMode.soft_deny` and `autoMode.hard_deny`; `/auto-mode-setup` drafts the entries. An org can switch it off with `permissions.disableAutoMode: "disable"`. https://code.claude.com/docs/en/auto-mode-config.md
- **`/goal <condition>`**: Claude keeps taking turns until a separate model judges the condition met, for example "all tests pass". Pair it with auto mode for unattended work. https://code.claude.com/docs/en/goal.md
- **Bash sandboxing** runs on macOS, Linux and WSL2 only, **not on native Windows**. The docs say it is not a security boundary; use a container or VM for that (devcontainer docs). https://code.claude.com/docs/en/sandboxing.md , https://code.claude.com/docs/en/setup.md
- **Prompt injection**: protections are the permission system, network-command approval, WebFetch summarisation through a separate model call, and workspace trust. A `-p` session shows no trust prompts. https://code.claude.com/docs/en/security.md

### 1.3 Extension points
- **Hooks**: configure in `~/.claude/settings.json`, `.claude/settings.json`, `.claude/settings.local.json`, managed settings, plugin `hooks/hooks.json`, or skill and agent frontmatter. Handler types: `command`, `http`, `mcp_tool`, `prompt`, `agent` (experimental).
  - Events: SessionStart, Setup, InstructionsLoaded, UserPromptSubmit, UserPromptExpansion, PreSkillShellCommand, MessageDisplay, PreToolUse, PermissionRequest, PostToolUse, PostToolUseFailure, PostToolBatch, PermissionDenied, Notification, SubagentStart, SubagentStop, TaskCreated, TaskCompleted, Stop, StopFailure, Interrupt, TeammateIdle, ConfigChange, CwdChanged, DirectoryAdded, FileChanged, WorktreeCreate, WorktreeRemove, PreCompact, PostCompact, PreModelSwitch, PostModelSwitch, SessionEnd, Elicitation, ElicitationResult.
  - Hooks run in subagents too. Set `async: true` for background hooks. https://code.claude.com/docs/en/hooks.md
- **Skills** live at `.claude/skills/<name>/SKILL.md`. Frontmatter keys: `name`, `description`, `when_to_use`, `argument-hint`, `arguments`, `disable-model-invocation`, `user-invocable`, `allowed-tools`, `disallowed-tools`, `model`, `effort`, `context: fork`, `agent`, `background`, `hooks`, `paths`, `shell` (`bash|powershell`), `metadata`.
  - Bundled skills include `/code-review`, `/batch`, `/loop`, `/run`, `/verify`, `/run-skill-generator` and `/doctor`.
  - **A project skill named `verify` or `simplify` runs before every commit** (v2.1.286+). That is a native place to hang our build, test and typecheck gate. https://code.claude.com/docs/en/skills.md
- **Plugins and marketplaces**: a plugin has a manifest at `.claude-plugin/plugin.json` and bundles skills, agents, hooks, MCP servers, workflows and mods. A marketplace is a repo with `.claude-plugin/marketplace.json`. Settings keys: `enabledPlugins`, `extraKnownMarketplaces`. Anthropic-hosted cloud sessions do **not** add marketplaces declared in the repo. https://code.claude.com/docs/en/plugins/overview.md , https://code.claude.com/docs/en/cloud-environments.md
- **Channels** (research preview): MCP servers that push events such as CI results or chat into a running session. https://code.claude.com/docs/en/channels.md
- **Headless**: `claude -p "..." --allowedTools ... --output-format json|stream-json`, plus `--permission-mode auto`. The Agent SDK is available in Python and TypeScript.
  - The docs say third-party products may not offer claude.ai login; the SDK expects API-key authentication. https://code.claude.com/docs/en/headless.md , https://code.claude.com/docs/en/agent-sdk/overview.md
  - Agent teams don't spawn in `-p`/SDK runs.

### 1.4 Cloud execution
- **Cloud sessions** (Pro, Max, Ultra, Team; Enterprise seats that include Claude Code):
  - The VM is Ubuntu 24.04 x86_64 with about 4 vCPU, 16 GB RAM and 30 GB disk. There is no extra VM charge; sessions draw on plan usage.
  - Preinstalled: Python, Node 22/24, Java, Go, Rust, **Docker + compose**, PostgreSQL 16, Redis and Chrome.
  - **The .NET SDK is not preinstalled**; install it with a setup script. The script is snapshotted only if it finishes in about 5 minutes; a SessionStart hook is the fallback for longer installs.
  - Default network allowlist includes `mcr.microsoft.com`, `dotnet.microsoft.com` and `nuget.org`. So a SQL Server Linux container in Docker plus SqlPackage is plausible; this has not been tested.
  - The GitHub proxy keeps the token out of the VM. It blocks GraphQL (`gh pr` and `gh issue` fail; use `gh api`) and blocks tag pushes and branch deletions. Network secrets are injected by the proxy.
  - Start a cloud session from the terminal with `claude --cloud "task"`; bring one back with `--teleport`; `/autofix-pr` watches a PR.
  - https://code.claude.com/docs/en/cloud-environments.md , https://code.claude.com/docs/en/claude-code-on-the-web.md
- **Cloud scheduled tasks** (formerly "routines"; research preview; Pro, Max, Ultra, Team, Enterprise):
  - Triggers: cron schedule (minimum 1 hour), an API POST endpoint, and GitHub events (PR opened/closed/labeled/synchronized, issues, releases), with filters on author, labels, branches and draft state.
  - Runs start in auto mode, push to `claude/*` branches and use claude.ai connectors.
  - Limits: 100 scheduled runs per hour per account; 30 "Run now"/API fires per hour per task. Usage draws on the plan.
  - Manage at claude.ai/code/routines or with `/schedule`. Desktop scheduled tasks and `/loop` run locally. https://code.claude.com/docs/en/routines.md , https://code.claude.com/docs/en/scheduled-tasks.md
- **Remote Control** connects claude.ai or mobile to a session on your own machine, which keeps local files, SQL Server and hooks available. https://code.claude.com/docs/en/remote-control.md
- **Self-hosted environments** (public beta; Team and Enterprise only): cloud sessions run on your own runners. https://code.claude.com/docs/en/self-hosted-environments.md
- **Claude Managed Agents** (API beta, header `managed-agents-2026-04-01`): an agent harness hosted on the API, with environments, sessions and scheduled deployments. It bills tokens plus **$0.08 per session-hour**, needs an API key and is not eligible for zero data retention. It is a platform for building your own agent product, not a dev-team tool. https://platform.claude.com/docs/en/managed-agents/overview , https://platform.claude.com/docs/en/about-claude/pricing

### 1.5 Review and PR automation
- **`/code-review [effort] [PR|branch]`**: a local review on any plan. Options: `--comment` posts inline comments on the PR; `--fix` applies the findings. https://code.claude.com/docs/en/code-review-local.md
- **Ultrareview** (`/code-review ultra`, `claude ultrareview [PR] --post`): a multi-agent cloud review with independently verified findings. Takes about 5-15 minutes. Pro, Max and Ultra get **3 free runs once**; after that about **$5-25 per run** in usage credits. Needs a claude.ai login. https://code.claude.com/docs/en/ultrareview.md
- **`/ship` and `/steward`** (CLI, v2.1.330+; native Windows from v2.1.339 with Git for Windows):
  - `/ship` commits, pushes, opens a PR, reviews it with `/code-review`, then **watches** it: fixes failing checks, conflicts and review comments.
  - The watch never merges. It needs auto mode and does not start in background sessions or in bypass mode. Usage counts against your plan.
  - https://code.claude.com/docs/en/ship-command.md
- **Claude Ship** (Team and Enterprise; billed as usage credits; Owner sets it up): https://code.claude.com/docs/en/claude-ship.md
  - **Code Review** (GA): runs on Anthropic infrastructure, finds issues, verifies them and ranks them by severity, then posts inline comments and a check run. Customise with `REVIEW.md` and `CLAUDE.md`. Trigger it on every push, once per PR, or by commenting `@claude review`. Spend limit is set in admin settings. https://code.claude.com/docs/en/code-review.md , https://code.claude.com/docs/en/code-review-costs.md
  - **PR Steward** (beta): pushes fixes for checks, conflicts and comments; never approves or merges.
  - **Claude Approvals** (beta): applies a `.claude/approvals.yml` policy (seats per path, where Claude may approve, `mode: observe`). https://code.claude.com/docs/en/approvals.md
- **GitHub Actions**, `anthropics/claude-code-action@v1` (latest v1.0.297, 2026-12-11, checked via the GitHub API):
  - Set up with `/install-github-app`. **Authentication: either `anthropic_api_key` (API billing) or `claude_code_oauth_token` from `claude setup-token` (draws on the Claude subscription)**, or Bedrock, Vertex or Foundry through OIDC.
  - Modes: interactive (`@claude` in an issue or PR) or automation (`prompt:`).
  - Only users with write access can trigger it; bots are rejected unless listed in `allowed_bots`.
  - Inputs include `claude_args` (for example `--max-turns`), `plugins`, `plugin_marketplaces` and `settings`.
  - Runs use GitHub Actions minutes. Use the App token, not `GITHUB_TOKEN`, so CI runs on Claude's commits.
  - https://code.claude.com/docs/en/github-actions.md
- Security plugins: `security-guidance` (Claude reviews its own edits in-session) and Claude Security (multi-agent vulnerability scan, also available in GitHub Actions). https://code.claude.com/docs/en/security-guidance.md , https://code.claude.com/docs/en/claude-security.md

### 1.6 Plans: which feature needs what (https://code.claude.com/docs/en/feature-availability.md)

| Feature | Pro | Max / Ultra | Team / Ent | API key only |
|---|---|---|---|---|
| CLI, subagents, hooks, skills, plugins, worktrees, agent view, `/code-review`, `/goal`, auto mode | yes | yes | yes | yes |
| Dynamic workflows | yes (switch on in `/config`) | yes | yes | yes |
| Agent teams (experimental) | yes | yes | yes | yes |
| Desktop app, cloud sessions, cloud scheduled tasks, Remote Control, ultrareview | yes | yes | yes (Remote Control is admin-enabled) | **no** |
| Projects | beta, waitlist | beta, waitlist | Owner enables | no |
| Code Review, PR Steward, Approvals (Claude Ship), analytics, managed settings, self-hosted runners | no | no | yes (usage credits) | no |
| GitHub Action | via OAuth token or API key | same | same | API key |

- Ultra is the new name for Max 20x ($200 a month, 10x Pro weekly usage, no 5-hour limit once verified); Max is the former Max 5x ($100). https://code.claude.com/docs/en/feature-availability.md , https://support.claude.com/en/articles/17728952-what-is-the-ultra-plan , https://support.claude.com/en/articles/11049741-what-is-the-max-plan
- Team: $25 per seat monthly or $20 annual (Standard seats include Claude Code), Premium $125/$100, **minimum 2 seats**. https://support.claude.com/en/articles/9266767-what-is-the-team-plan
- API prices (per million tokens): Opus 5.5 $4 input / $20 output; Sonnet 5.5 $2 / $10. https://platform.claude.com/docs/en/about-claude/pricing
- Claude.com/pricing could not be reached from this machine.

---

## 2. OpenAI Codex (docs: https://learn.chatgpt.com/llms.txt)
- **Surfaces**:
  - The ChatGPT desktop app (Codex inside, Windows native with PowerShell and a Windows sandbox, or WSL2), with worktrees, scheduled tasks, plugins and skills. https://learn.chatgpt.com/docs/windows/windows-app.md
  - Codex CLI (standalone Windows installer); IDE extension; `codex exec` for scripts and CI; the Codex SDK; mobile.
  - "dots", an always-on agent (not evaluated).
- **Codex Cloud**: each task gets its own VM workspace; publish reusable environments with setup scripts, network allowlists and network secrets. VM size: Plus 2 vCPU / 8 GiB / 8 GiB disk; Pro, Business and Enterprise 4 vCPU / 16 GiB / 32 GiB. Saved VM state is kept for 7 days. No GitHub Enterprise Server. https://learn.chatgpt.com/docs/environments/cloud-environments.md
  - The `codex-universal` base image has no .NET and no documented Docker daemon (checked the Dockerfile via the GitHub API). SQL Server in Codex Cloud is therefore unproven.
  - **"Codex Cloud (Legacy)" still backs Code Review and the GitHub and Linear integrations and is slated for deprecation.** https://learn.chatgpt.com/docs/environments/cloud-environment.md
- **GitHub**: `@codex review` and automatic reviews post a standard GitHub review that flags P0/P1 issues only and follows `## Code Review Rules` in `AGENTS.md`. `@codex security review` is in preview. `@codex <other text>` starts a legacy cloud task that can push a fix. https://learn.chatgpt.com/docs/third-party/github.md
  - `openai/codex-action@v1` runs `codex exec` and needs an API key. Windows runners need `safety-strategy: unsafe`. https://learn.chatgpt.com/docs/github-action.md
- **Multi-agent**: subagents are on by default (`/subagents` in the CLI). Custom agents go in `.codex/agents/*.toml`; limits are set under `[agents]` with `agents.max_concurrent_threads_per_session`. https://learn.chatgpt.com/docs/agent-configuration/subagents.md
- **Pricing**: Free, Go $8, Plus $20, Pro $100/$200/$500, Business $20 annual or $25 monthly per user (2+ users). API-key use of the CLI, SDK and IDE gets **no cloud features** (no GitHub review, no Slack). https://learn.chatgpt.com/docs/pricing.md
- **Flow**: issue or prompt → cloud task → diff → PR → `@codex review`. Approval gates come from sandbox modes and approval policies, plus "auto-review" of escalations. https://learn.chatgpt.com/docs/agent-approvals-security.md
- **Verdict**: useful as an *independent* second reviewer (`@codex review` costs a Plus seat). Running two primary agents duplicates config (AGENTS.md vs CLAUDE.md).

## 3. GitHub Copilot coding agent and Agent HQ
- **Flow**: delegate from the Agents tab, an issue assignment, Mobile or VS Code. Copilot plans and implements on one branch with **one PR per task**, then Copilot code review runs. "Watch and fix" (Agent Merge) handles failing workflows and merge conflicts. https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent
- **Where it runs**:
  - GitHub Actions-based: single repo, 59-minute hard cap, custom runners and self-hosted runners allowed.
  - Cloud sandbox: can span repos, honours the firewall allowlist.
  - Remote/custom environment.
  - The page says only that compute draws on the GitHub account allowance. (Same URL.)
  - Customisation: custom instructions, custom agents, skills, MCP, hooks.
- **Agent HQ / third-party agents** (public preview): Claude and Codex as coding agents for Copilot Pro, Pro+, Max, Business and Enterprise. Start them from the Agents tab, by assigning an issue, or with `@AGENT_NAME` in PR comments. They consume Actions minutes and "AI credits". Business and Enterprise must switch them on at enterprise and org level. https://docs.github.com/en/copilot/concepts/agents/about-third-party-agents
  - Earlier: one premium request per session, $0.04 per extra request, preview since 2026-02-04. https://github.blog/changelog/2026-02-04-claude-and-codex-are-now-available-in-public-preview-on-github/ **(secondary for the figures)**
- **For us**: a GitHub-native, issue-driven queue that can run Claude. However, a Windows-specific stack and SQL Server need runner setup (`copilot-setup-steps.yml` exists per earlier docs, not re-verified). The agent will not see our local skills unless they are committed; `.claude/skills` loading by the third-party Claude agent is unverified.

## 4. Others (not verified this pass; usage limit)
Cursor cloud agents and Bugbot, Google Jules, Devin, Factory Droids, Amp, and Kiro's autonomous agent were **not checked against primary sources in this pass**. The table rows are placeholders. Revisit only if the Claude-centred plan below leaves a gap that one of them clearly fills, for example Kiro's spec → task flow.

---

## What a Claude-Code-centred factory can do natively today, with no extra tools
1. **Requirement understanding**: plan mode plus a `planner` subagent in `.claude/agents/` that reads `R&D/` and writes `AIDocs/Features/*/design.md` and `planning.md`. `/deep-research` and custom dynamic workflows draft plans from several angles and cross-check them.
2. **Parallel development**: `claude --bg` and agent view on the Windows box, each session in its own worktree that ends in a draft PR. Or subagents with `isolation: worktree`. Or a saved workflow (`.claude/workflows/`) that fans out one phase per agent. `/goal "dotnet build + tests + mobile typecheck pass"` with auto mode keeps a session going until the gate passes.
3. **Built-in gates**: a project skill `.claude/skills/verify/SKILL.md` that runs our verify commands **before every commit**. Stop and PostToolUse hooks give deterministic checks. `autoMode.soft_deny` / `hard_deny` keep guardrails such as "no DACPAC deploy to non-local DB" and "no push to main".
4. **Review**: `/code-review` per PR, ultrareview on large changes (paid after 3 free runs), and a `code-reviewer` subagent loaded with the repo's review skills. `/ship` reviews, opens the PR and watches CI and comments until the PR is ready, but never merges.
5. **Cloud and async work**: `claude --cloud` tasks and Projects threads, as long as the setup script installs the .NET SDK and starts a SQL Server container in Docker. That is plausible on 16 GB but must be proven. Auto-fix on PRs.
6. **Maintenance**: cloud scheduled tasks with nightly or GitHub-event triggers (dependency or docs drift, issue triage, review on `pull_request.opened`). The `@claude` GitHub Action turns an issue into a PR using the subscription OAuth token.
7. **Packaging**: put agents, skills, hooks and workflows into a repo-local plugin or marketplace. Note that cloud sessions load committed `.claude/` directly, not repo-declared marketplaces.

## Gaps that need another tool (or a plan upgrade)
- **Merge authority and policy-based approval**: Claude Ship's Code Review, PR Steward and Approvals need **Team (min 2 seats) and usage credits**. On Pro or Max, use GitHub branch protection plus required CI checks, and merge by hand. Nothing native merges for you, by design.
- **A GitHub-native issue queue that dispatches agents**: Projects (beta, waitlist on Pro) or scheduled tasks with GitHub issue triggers come close. Otherwise use the `@claude` GitHub Action, or Copilot Agent HQ.
- **CI that proves .NET + SQL Server**: we still need our own GitHub Actions workflow (Windows or Linux runner with a SQL Server container) as the source of truth; agents only react to it.
- **Cloud parity for local-only config**: cloud threads skip `.mcp.json`, `settings.json` hooks, permissions and `env`. Use Remote Control threads on the Windows machine for work that needs local SQL Server, the Android emulator or hooks.
- **Sandboxing on native Windows**: there is no Bash sandbox. Use WSL2, a devcontainer, or cloud sessions for untrusted or unattended runs.
- **Agent teams** are experimental, CLI-only and non-isolated; avoid them for coding. Dynamic workflows plus worktrees are the safer way to fan out.
- **Usage budget**: parallel agents, workflows, Projects and PR watchers all draw on the plan. Pro is tight. Max or Ultra is realistic for several agents a day; Claude Ship and ultrareview bill separately as usage credits.
- **Independent second model**: optional `@codex review` (Plus $20) gives a different-vendor review signal.
