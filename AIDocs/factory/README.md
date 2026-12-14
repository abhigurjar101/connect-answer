# Developer factory

How Claude Code agents build Connect Answer. This is about developer agents; the product AI runtime is `backend/src/connect/ai`.

| File | What |
|---|---|
| [connect-answer-ai-factory.md](connect-answer-ai-factory.md) | Factory policy: roles, skills, merge lanes, verify gate, how it grows |
| [agent-policy.md](agent-policy.md) | Rules every developer agent follows |
| [tool-permissions.md](tool-permissions.md) | What developer agents may and may not do |
| [task-contract.schema.json](task-contract.schema.json) | Schema for a task handed to an agent |
| [research/2026-12-12-agentic-software-factory.md](research/2026-12-12-agentic-software-factory.md) | Research behind the factory, with source notes A–F in the folder of the same name |

Roles: `.claude/agents`. Skills: `.claude/skills`. Lanes and the factory log: `.ai/factory`.
