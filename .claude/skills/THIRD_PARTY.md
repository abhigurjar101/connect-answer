# Third-party skills and plugins

Most skills in this folder are ours (verify, deliver-change, fix-bug, add-migration, add-module, ai-behaviour-change, invariant-scenario, deep-research, factory-grow). The skills below are copied from upstream, read in full, and given a "Connect Answer note" at the top where they clash with `AGENTS.md`. When a vendored skill and `AGENTS.md` disagree, `AGENTS.md` wins.

## Vendored skills (MIT)

| Skill | Upstream | Commit | Changes |
|---|---|---|---|
| python-testing | [affaan-m/ECC](https://github.com/affaan-m/ECC) `skills/python-testing` | 4adeee67 | Note added |
| react-testing | affaan-m/ECC `skills/react-testing` | 4adeee67 | Note added |
| healthcare-phi-compliance | affaan-m/ECC `skills/healthcare-phi-compliance` | 4adeee67 | Note added (no RLS in tenant DBs) |
| hipaa-compliance | affaan-m/ECC `skills/hipaa-compliance` | 4adeee67 | Note added |
| react-best-practices | [vercel-labs/agent-skills](https://github.com/vercel-labs/agent-skills) `skills/react-best-practices` | 18e8440f | SKILL.md and rules/ only; note added |
| postgres-best-practices | [supabase/agent-skills](https://github.com/supabase/agent-skills) `skills/supabase-postgres-best-practices` | c9be0e93 | Renamed, description narrowed, note added |

Not vendored on purpose: the whole ECC plugin (`ecc@ecc`: 72 agents, 328 skills and always-on hooks, too much noise next to our factory) and ECC `fastapi-patterns` (runs `create_all` on start, puts SQLAlchemy in the service layer, own JWT login; all against `AGENTS.md`).

To refresh one: copy the upstream folder again, put the note back, update the commit here, and open a PR (`.claude/**` is a red-lane path).

## Team plugins

Declared in `.claude/settings.json` (`extraKnownMarketplaces` and `enabledPlugins`) and installed by `scripts/setup/setup-claude.ps1`.

Marketplaces owned by individuals are pinned to the commit we reviewed (`ref` = full SHA; needs Claude Code 2.1.324+): `karpathy-skills` at 2c606141, `ponytail` at 5cc61361. They run code or always-on rules in every session, so they never move without a PR. To upgrade one, read the upstream diff, change the SHA, and open a PR. Anthropic-owned marketplaces (`claude-plugins-official`, `anthropic-agent-skills`, `healthcare`) follow their default branch.

| Plugin | Why we have it | Watch out |
|---|---|---|
| pyright-lsp, typescript-lsp | Go-to-definition, references and type errors for Python and TypeScript | Needs `pyright-langserver` and `typescript-language-server` on PATH (the setup script installs them) |
| context7 | Current docs for FastAPI, SQLAlchemy, Alembic, React, Vite, TanStack Query, Expo | Hosted MCP; send library names, never code with PHI |
| microsoft-docs | Azure, Entra ID, Key Vault, Azure OpenAI docs | |
| playwright | Drive the apps in a browser for QA and e2e tests | Local only; never point it at production |
| expo | `ui/apps/mobile` (Expo Router, EAS) | |
| frontend-design | Distinctive UI for main-web, admin-web, marketing-web | Follow `ui/packages` design tokens first |
| security-guidance | Pattern warnings on edits and a background security review of commits | Uses model tokens on commit |
| superpowers | Brainstorming, TDD, systematic debugging, verification before completion | Factory skills come first (see `AGENTS.md`) |
| document-skills | PDF, Word, Excel, PowerPoint: fax intake samples, reports | |
| claude-api | The product AI uses the Anthropic SDK | |
| healthcare | FHIR R4, prior auth, ICD-10, NPI registry, CMS coverage, clinical-note and document extraction | Hosted MCP servers: look up codes and NPIs, never send patient data |
| andrej-karpathy-skills | Think first, keep it simple, surgical changes, goal-driven | |
| ponytail | Smallest working change; `/ponytail-review` to cut over-engineering | Always on by default; `/ponytail lite` or `/ponytail off` per developer. Leave the webhook option empty |
