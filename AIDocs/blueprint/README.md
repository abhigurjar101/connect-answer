# Final Platform Blueprint — NextGen (Python · PostgreSQL · React · Azure)

**Status:** Final for project kickoff — 18 November 2026  
**Built from:** `PythonPlatform/`, `Decisions/` and `Architecture_Document_Reconciliation_Package_AZURE_2026-11-18/` (v2 files). The source folders are unchanged.

This folder is the single starting point for the kickoff. If a document outside this folder disagrees with one inside it, this folder wins.

---

## 1. Authority order

When two documents disagree, the higher one wins:

1. **`ApplicationDecisions/`** — ADR-001…013 (application decisions, approved 18 Nov 2026).
2. **`PythonPlatform/01-platform-architecture.md`** — portable platform policy.
3. **`PythonPlatform/02-tech-stack-python-postgres-react.md`** — technology binding.
4. **`PythonPlatform/03-repository-structure.md`** — repository layout only. It cannot override tenancy, hosts, messaging, frontend or security policy.
5. **`PythonPlatform/04`–`22`, `05a`** — detailed blueprint chapters (see §5 for known drift).
6. **`Decisions/`** — blueprint ADRs 001–017. These are the source rationale; the crosswalk to application ADRs is in `ApplicationDecisions/ADR-001-010_FINAL_DECISIONS_AND_ADR-004_COST_MODEL.md`.
7. **`04-technical-architecture.html`** — presentation overview. It mirrors 1–4 and is never the source of a decision.

## 2. Suggested reading order for kickoff

1. `ApplicationDecisions/ADR-001-010_FINAL_DECISIONS_AND_ADR-004_COST_MODEL.md` — every decision on one page, ADR-004 Azure, and the ADR crosswalk.
2. `ApplicationDecisions/ADR-011-013_AZURE_BINDINGS.md` — object storage, email, cache.
3. `04-technical-architecture.html` — visual overview (open in a browser).
4. `PythonPlatform/01` → `02` → `03`.
5. By role: backend `05`, `05a`, `08`, `09`, `16`, `17`, `21`, `22`; frontend `11`–`14`; DevOps/SRE `15`, `18`, `20`, `22`, **`23` (Azure components and versions)**; security `09`, `19`.

## 3. Folder map

```text
Final-Platform-BluePrint/
├── README.md                          # this file
├── 04-technical-architecture.html     # overview (links rewritten to this folder)
├── ApplicationDecisions/
│   ├── ADR-001-010_FINAL_DECISIONS_AND_ADR-004_COST_MODEL.md
│   ├── ADR-004_AZURE_STRATEGIC_CLOUD_INCREMENTAL_COST_MODEL.md   # generated from the pack — edit the pack
│   └── ADR-011-013_AZURE_BINDINGS.md
├── PythonPlatform/                    # blueprint chapters 01–23 + 05a + README index (23 = Azure environment components)
└── Decisions/                         # blueprint ADRs 001–017
```

## 4. What was chosen, and what was left out

| In this folder | Taken from | Why |
|---|---|---|
| `PythonPlatform/01`, `02`, `03` | Reconciliation package `*_RECONCILED_v2.md` (renamed) | Latest reviewed versions; include the Azure, four-app and three-database decisions |
| `04-technical-architecture.html` | `04-technical-architecture_RECONCILED_v2.html` (renamed) | Latest; links now point inside this folder |
| `ApplicationDecisions/*` | Reconciliation package v2 / accepted files (renamed without `_v2`) | Final decisions |
| `PythonPlatform/04`–`22`, `05a`, `README.md` | `PythonPlatform/` | Only version that exists; copied unchanged, except that the README index row for 03 now points to the final 03 |
| `Decisions/001`–`017` | `Decisions/` | Unchanged |

**Left out (superseded or history):**
- `PythonPlatform/01`, `02`, `03` (pre-reconciliation). The old generic 03 used `db/postgres/...` and a `sample_contract/sample_service` module shape; the final 03 replaces it.
- `PythonPlatform/Proposed-Structure-refined.md` — became the final 03.
- `PythonPlatform/Platform Blueprint Review.html` — the 17 Nov review report (history, not blueprint).
- Every non-v2 file in the reconciliation package, `ADR-011-013_AZURE_BINDINGS_PROPOSED.md`, and `CHANGES_v2.md` (change log; it stays in the package).

<a id="not-in-this-package"></a>
**Not in this package:** the HTML's sibling pages "2 · Platform vision & architecture" and "4 · Implementation guide", and the `UIArchitecture/`, `Features/`, `Guidelines/`, `Research/` and `Architecture/` folders that some chapters and blueprint ADRs link to. None of them exists under `NextGen-python`, so those links (about 39) do not resolve. If they matter for kickoff, add them from the original AIDocs.

---

## 5. Known drift to close in kickoff week

The application ADRs (§1, level 1) already decide each of these. The detailed chapters still carry older wording, so these are documentation fixes, not open decisions.

| # | Where | Says | Final decision | Action |
|---|---|---|---|---|
| 1 | `15` §2–§3, `10` (Compose and transport rows), `06` build step 12, `19` broker rows | RabbitMQ is a default local service and a "Must" transport | **ADR-005:** PostgreSQL outbox/jobs first; RabbitMQ optional, only when its trigger is met | Make RabbitMQ an optional profile/row |
| 2 | `15` §3 default profile, `19` TLS row | "Redis" in the local stack | **ADR-013:** Valkey for local/CI; Azure Managed Redis in production | Say Valkey locally |
| 3 | `15` §2 note, `22` §7 licence policy | Redis licence terms fail the policy | **ADR-013:** the policy applies to *self-hosting* Redis; consuming the managed service is accepted | Add the managed-service note to 22 §7 |
| 4 | `15` §2 | Object storage "S3-compatible / Azure Blob"; web apps listed as `main-web / admin-web` | **ADR-011:** Azure Blob adapter. **ADR-008:** four apps, including `marketing-web` | Update the rows |
| 5 | `01` §4 and `21` (import-linter row cites "03 §3") vs final `03` §2 | Module shape `Contract / Service / Data / Tests` (from Sample) vs `contract.py / domain / application / infrastructure / api / tests` | **Not yet aligned — decide before scaffolding `tenants`** | Pick one module template and update the other document |
| 6 | `07`, `15`, `17` (incl. its "03 §7" link) and the HTML §2 repo tree | `db/postgres/...` paths; the HTML tree also shows the older blueprint layout (`deploy/{docker,k8s,config}`, `tools/`) | **Final 03:** `database/{control_plane,platform,tenant}` with three Alembic lines | Update paths and links |

Item 5 is the only one that needs a decision rather than an edit.

## 6. Change rule from here

- Edit documents **in this folder**. Do not create new `_v2`/`_RECONCILED` copies.
- A change to a decision goes in `ApplicationDecisions/` first, then into the chapters.
- `ADR-004_…COST_MODEL.md` is generated from the decision pack; edit the pack.
