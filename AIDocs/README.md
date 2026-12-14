# AIDocs

Design, decisions and plans for Connect Answer. Code, `AGENTS.md` and the files under `database/`, `deploy/` and `ui/` win over anything here when they disagree.

## Where to look

| You need | Read |
|---|---|
| The target platform (approved 18 Nov 2026, read-only source) | [blueprint/README.md](blueprint/README.md) |
| What we adopt from it, local decisions D1–D43, status | [architecture/blueprint-adoption.md](architecture/blueprint-adoption.md) |
| Repository ADRs, database and security models | [architecture/](architecture/README.md) |
| What a module does and its rules | [modules/](modules/README.md) |
| Product vision, glossary, research notes | [product/](product/README.md) |
| Build plans and requirements | [requirements/](requirements/README.md) |
| Gap analyses, decisions D-NN / O-NN, reviews, owner briefs | [12-Modernization/](12-Modernization/README.md) |
| December demo plan and designs | [14-Demo-Delivery/](14-Demo-Delivery/README.md) |
| Deploying, Azure bring-up, runbooks | [operations/](operations/README.md) |
| Manual test scripts and AI evaluation cases | [testing/](testing/README.md) |
| Engineering gates and review owners | [engineering/](engineering/README.md) |
| Developer agents: factory policy, lanes, agent rules | [factory/](factory/README.md) |

Design tokens are a build input, not a doc: `ui/packages/design-tokens/tokens/brand.tokens.json`.

## Authority

When documents disagree: blueprint `ApplicationDecisions/` ADR-001–013 > blueprint chapters 01 > 02 > 03 > 04–22 > blueprint `Decisions/` 001–017. [architecture/blueprint-adoption.md](architecture/blueprint-adoption.md) records where this repository resolves a conflict or decides something the blueprint leaves open.

## Conventions

- Folder names are plain lowercase words. `12-Modernization` and `14-Demo-Delivery` keep their names until the December demo branches merge, then move to `modernization/` and `delivery/2026-12-demo/`.
- One topic per file. A dated review or plan gets a dated file name (`2026-12-13-...`) and is not edited later; write a new one.
- Add a file to its folder's README table when you add it.
- No PHI, secrets or production data.
