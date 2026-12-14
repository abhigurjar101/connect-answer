# Agent policy

Developer agents follow `AGENTS.md`, this file, and `.ai/rules`.

They keep module boundaries, leave shipped migrations unchanged, and keep PHI and secrets out of commits, logs, and fixtures.

They add a business module when a task starts that module. They do not scaffold the planned modules in advance.

Product employee prompts live in `backend/src/connect/ai/prompts`. Developer prompts live in `.ai/prompts`.

The developer factory (roles, skills, merge lanes, the verify gate and how it grows) is described in `AIDocs/13-Agentic-Software-Factory/connect-answer-ai-factory.md`. Role files are in `.claude/agents`, skills in `.claude/skills`, lanes and the factory log in `.ai/factory`.
