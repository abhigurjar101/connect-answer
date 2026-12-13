# Developer factory: machine-readable parts

Policy and rollout: `AIDocs/13-Agentic-Software-Factory/connect-answer-ai-factory.md`.

| File | What it is |
|---|---|
| `lanes.toml` | Green, amber and red paths and the protected tests. Read by `scripts/factory/lanes.py`, the implementer's guard hook, the reviewer and the PR pipeline stage. Red to change. |
| `log.md` | One row per delivered change: lane, verify rounds, review findings, rework, human minutes, lesson. The evidence the factory grows from. |
| `backlog.md` | Growth steps proposed from the log, and the ones done with their evidence. |

Scripts: `scripts/factory/lanes.py` (lane of a change), `scripts/factory/verify.py` (the gate; `--hook` is the Stop hook), `scripts/factory/guard.py` (blocks the implementer from editing protected paths). Tests: `backend/tests/unit/test_factory_lanes.py`.

Skills: `.claude/skills`. Roles: `.claude/agents`. Hooks: `.claude/settings.json`.
