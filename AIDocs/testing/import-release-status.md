# Import release status | 18 December 2026 (Asia/Calcutta)

**Verdict: NO-GO** for staging promotion, production deployment, and clinical / patient use.

This note refreshes `import-preproduction-audit.pdf` from a Linux cloud-agent
verification of revision `87f6e3465eb5d7af6236386f61a74a3ddd498784`
(`feat(importing): harden release boundary, OCR/summaries, and import portal UI`).
It does **not** authorize deploy, staging sign-off, ClamAV go-live, FR 17 policy
acceptance, or clinical use. Approvals listed as missing remain missing.

Working tree at the start of this run: clean on `main` (no uncommitted changes).

## Verification completed this run

| Check | Result |
| --- | --- |
| Uncommitted / dirty tree | Clean |
| `ruff check backend scripts` | PASS |
| `ruff format --check backend scripts` | PASS (2370 files) |
| `lint-imports` | PASS (152 kept, 0 broken) |
| `pyright` | PASS (0 errors) |
| Import release pytest set (importing module + release/API/relay/DB suites) | **266 passed**, 1 skipped (Apple Vision on macOS) |
| Full pytest `-m "not migration"` | **5347 passed**, 6 skipped, 38 deselected |
| Migration pytest `-m migration` | **38 passed** |
| Released migrations immutable | PASS |
| OpenAPI drift vs `contracts/openapi.json` | NONE |
| Importing UI Vitest | **23 passed** |
| UI workspace lint / typecheck / tests / web builds | PASS |

Database tests used a disposable local PostgreSQL 16 with `pgvector`
(`CONNECT_TEST_DATABASE_URL`, prefix `relchk_`). Credentials were not logged.

Change-based `scripts/factory/verify.py` reports “nothing to verify” on clean
`main`; the checks above were run explicitly for release evidence.

## Clinical guards and security (reviewed, not newly approved)

Present and covered by tests / config overlays:

- Upload UI notice: “Business contacts only — do not upload patient information.”
- `summary_only` jobs cannot be analyzed or committed to leads.
- Import models use `azure_model(..., allow_groq=False)`; shared `azure_model`
  defaults `allow_groq=False`. Stage/prod `common.env` have no `CONNECT_GROQ_*`.
- Stage/prod malware scanner: `ClamAvScanner` with empty host **fails closed** at
  `scan()` (`ServiceUnavailableError`). Overlay comment leaves
  `CONNECT_CLAMAV_HOST` for ops.
- Unconfigured stage/prod object store fails closed (no local disk / no-op delete).
- Summary audit events carry metadata only (`file_id`, `source`, `text_source`,
  `characters_read`), not document text.
- Expired jobs are blocked before model invocation.

Still **not** clinical authorization: summarizer prompts can describe clinical
document types for synthetic/staff tooling. Clinical intake remains disabled
until a clinical owner approves a separate intake workflow (see
`import-release-design.md`).

## `CONNECT_IMPORT_LLM_SUMMARY_ENABLED`

**Not present** in this repository (settings, `.env.example`, deploy overlays,
git history). Summaries are wired whenever
`build_document_summarizer` / `ImportingRuntime.summarizer` is built; there is
no dedicated kill-switch env var under that name.

Implications for release:

- There is nothing to “turn on” via `CONNECT_IMPORT_LLM_SUMMARY_ENABLED`.
- Disabling summaries today requires removing/not wiring the summarizer, or
  withholding Azure model credentials (stage/prod already decline Groq).
- Adding this flag would be a product/config change (likely amber/red for
  `platform/config` + deploy overlays) and was **not** implemented in this
  refresh. Do not invent the setting in overlays.

## Missing human approvals (do not fabricate)

| Gate | Status | Owner action needed |
| --- | --- | --- |
| **RED lane / design** | Import release design approved 17 Dec 2026 for implementation and synthetic testing only — **not** deploy | Person must approve any PR that touches red paths (`deploy/**`, `infrastructure/**`, auth/tenancy, etc.) before merge |
| **Staging QA** | Missing | Signed-in staging browser run; Azure model + Azure OCR measurement; scanner outage and scheduled purge against staging |
| **ClamAV** | Missing | Declare ClamAV (or approved scanner) under `deploy/`; set `CONNECT_CLAMAV_HOST` in stage/prod; prove healthy scan path. Until then fail-closed is correct — **do not bypass** |
| **FR 17 / 20 cancellation policy** | Implemented, awaiting sign-off | Person must confirm per-batch commit (250-row deliveries, applied rows kept, cancel stops later batches / redelivery). Alternative atomic-abort policy was not taken |
| **Clinical use** | Off by policy | Clinical owner must approve a separate intake-only workflow before patient documents |
| **Storage container** | Code default includes `universal-imports` | Infrastructure owner must apply/confirm private container on existing accounts and a synthetic round trip |
| **Provider / non-local Groq** | Stage/prod Groq-free | Separate approval still required before any non-local Groq |

## Remaining technical gaps (not code defects found this run)

- No ClamAV Kubernetes manifests under `deploy/` (local Compose profile only).
- No signed-in staging evidence from this agent.
- Apple Vision OCR untested on Linux; Windows OCR skipped on Linux (expected skips).
- Local/cloud agent Azure fields were empty; Azure Document Intelligence / Azure
  OpenAI accuracy was not re-measured here.

## Rollback / stop conditions (unchanged)

On wrong-person, wrong-dose, missing-page, or eligibility error: stop rollout,
disable summary features, restore the prior approved application build. Do not
downgrade released migrations. Do not weaken fail-closed scanner or Groq-off
boundaries to ship.

## Related documents

- Design boundary: `import-release-design.md`
- Pre-production test prompt: `import-preproduction-prompt.md`
- One-page PDF twin: `import-preproduction-audit.pdf`
- Deploy layout / hosts: `deploy/README.md`
