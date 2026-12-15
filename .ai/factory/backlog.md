# Factory backlog

Growth steps for the developer factory. Each step waits for its trigger; `factory-grow` moves it to Done with the evidence.

## Waiting for a trigger

| Step | Trigger | Lane |
|---|---|---|
| Azure DevOps branch policy on `main`: required build validation (`azure-pipelines.yml`), no direct pushes | Now: needs a project admin (manual setting) | red |
| Required reviewers by path on red areas (`.ai/factory/lanes.toml` `[red]`, `AIDocs/engineering/code-reviewers.md`) | Now: needs a project admin and named owners | red |
| First invariant scenarios in `backend/tests/invariants/` (tenant A cannot reach tenant B; browser tenant id ignored; dev bypass inert outside local) | Next red-lane change (identity move, billing, PHI) | red |
| Run AI golden evaluations as a pipeline step with a baseline file | Next `ai-behaviour-change` run | amber |
| Mypy strict ratchet stops being advisory | Backend turns strict (D13) | red |
| Auto-complete for green-lane PRs | Branch policy enforced and 10 green PRs with no rework | red |
| Headless `claude -p` review step in the PR pipeline (Azure DevOps has no `@claude` app) | Review time per PR is the measured bottleneck; API key or plan terms agreed | red |
| Parallel implementers (`claude --bg`), saved workflows in `.claude/workflows/` | Two independent slices waiting while one implementer runs, for 2+ weeks | amber |
| Orchestrator pilot (Archon) | Dispatch is the bottleneck for 2-3 weeks after the above | red |

## Done

| Date | Step | Evidence |
|---|---|---|
| 2026-12-13 | Stage 1: lanes, verify gate and Stop hook, implementer guard, 8 skills, 5 roles, PR lane stage | Research verdict 2026-12-12 adapted to Connect Answer |
| 2026-12-14 | `deep-research` skill, listed from `AGENTS.md` | Owner asked for competitor and industry notes in the Harmony pattern. The repo had the Harmony folder and no skill. Claude Code's `/deep-research` workflow is a product feature, not a file here. |
