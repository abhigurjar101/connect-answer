# Claude Code onboarding: Connect Answer AI

Every developer on this repo runs Claude Code with the same skills, agents, hooks and rules. This page says how to get that setup and what you may change for yourself. The product AI runtime in `backend/src/connect/ai` is a different thing; this page is about the coding agent.

## 1. First day

1. Sign in to Claude Code with your **company Team account**, not a personal one.
2. Clone the repo, then follow "Local work" in `README.md`. At minimum, run:

   ```powershell
   powershell -File scripts/setup/bootstrap.ps1
   ```

   The factory's Stop hook runs `scripts/factory/verify.py` through `uv`, so Claude Code can't finish a change cleanly without this step.
3. Install the team plugins and check the setup (safe to run again after every pull):

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\setup\setup-claude.ps1
   ```

   It adds the plugin marketplaces, installs every plugin listed in `.claude/settings.json`, installs the Python and TypeScript language servers, and ends with `check-claude.ps1`. The list and the reasons are in `.claude/skills/THIRD_PARTY.md`.

4. Open Claude Code in the repo folder and **trust the folder** (restart it if it was open). Ask "what skills do you have?" You should see the factory skills (verify, deliver-change, fix-bug, add-migration, add-module, ai-behaviour-change, invariant-scenario, factory-grow), the vendored skills (python-testing, react-testing, react-best-practices, postgres-best-practices, healthcare-phi-compliance, hipaa-compliance) and plugin skills such as `superpowers:*`, `healthcare:*`, `ponytail` and `document-skills:pdf`.
5. Read `AGENTS.md`, then `AIDocs/13-Agentic-Software-Factory/connect-answer-ai-factory.md` for how lanes, roles and the verify gate work.

## 2. What the team shares (committed, reviewed by PR)

| What | Where | Notes |
|---|---|---|
| Rules for the coding agent | `AGENTS.md` (loaded through `CLAUDE.md`), `AIDocs/11-Agent`, `.ai/` | |
| Skills | `.claude/skills/` | Claude uses them without being asked when they apply |
| Plugins | `.claude/settings.json` (`enabledPlugins`) | Installed per machine by `scripts/setup/setup-claude.ps1`; see `.claude/skills/THIRD_PARTY.md` |
| Agent roles | `.claude/agents/` | spec-analyst, test-author, implementer, reviewer, qa |
| Hooks and permissions | `.claude/settings.json` | Stop hook = quick verify gate |
| Merge lanes and factory log | `.ai/factory/` | Lane = the strictest lane of any file touched |
| Verify gate | `scripts/factory/` | Also runs in CI (`.azuredevops/pipelines/factory.yml`) |

To change any of these, open a PR. The `factory-grow` skill is the usual way to add a skill, agent or check. Never connect an MCP server to a production database; tenant data includes PHI.

## 3. What you may add for yourself (never committed)

| What | Where |
|---|---|
| Personal settings and permissions for this repo | `.claude/settings.local.json` (gitignored) |
| Skills, plugins and settings for all your projects | `%USERPROFILE%\.claude\` |
| Personal notes for Claude in this repo | `CLAUDE.local.md` |

Your personal settings are added on top of the team settings; they don't replace them. Don't turn off the Stop hook for this repo. If a personal skill turns out to help everyone, bring it in with a PR.

## 4. Staying in sync

- After pulling, run `scripts\setup\setup-claude.ps1` (installs any new team plugin, then checks).
- If the Stop hook blocks you, run `uv run --frozen python scripts/factory/verify.py --quick` to see why.
