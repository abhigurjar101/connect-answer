Import and document summary audit
Refreshed 18 December 2026 from local synthetic + production-boundary evidence
NO-GO for production deploy and patient use

This run rechecked the Universal Intelligent File Import Engine on Linux against
REQUIREMENTS.md FR coverage in the automated suites, MODEL_REQUIREMENTS.md boundary
wiring, AGENTS.md tenancy/migration rules, and AIDocs/testing/import-release-design.md.
Synthetic fixtures and a throwaway PostgreSQL only. No real patient or customer files.
This page is evidence, not deployment authorization.

Build under test: 87f6e34 (87f6e3465eb5d7af6236386f61a74a3ddd498784)
Commit subject: feat(importing): harden release boundary, OCR/summaries, and import portal UI
Tested at: 2026-12-18 15:53 IST (Asia/Calcutta)
Environment: Ubuntu cloud agent, PostgreSQL 16 + pgvector, ClamAV 1.5.5 (local TCP 3310),
Python 3.14 via uv, pnpm 10.20 / Vitest 4. CONNECT_TEST_DATABASE_URL set to disposable local DB.

Automated results (this run)
- Canonical importing pytest suite: 266 passed, 1 skipped (Apple Vision / macOS).
  Paths: modules/importing, test_importing_api, test_import_release_boundary,
  test_groq_integration, test_fixture_scan, test_universal_import_db, test_import_relay.
- Production-critical DB batch: 7/7 passed (summary_only_http_batch, retention x2,
  dispatch commit, relay reimport/rollback, cancel between batches, cancel after finish).
- Release boundary unit tests: 16/16 passed (no Groq in prod/stage; Azure wins; ClamAV
  fail-closed when host empty; unconfigured cloud storage refuses delete; expired jobs
  blocked before model; audit metadata-only; universal-imports in Azure storage TF).
- Production wiring unit test: Azure blob + Azure OpenAI only in prod settings: PASSED.
- Alembic all lines upgrade-to-head + forward-only + tenant no RLS: 7/7 passed.
- Format/OCR release suite (test_release_formats + clamav unit + fixture scan): 157 passed.
- UI: main-web importing Vitest 23/23; Sam Imports 2/2.
- Import-linter: 152 contracts kept, 0 broken (including Importing* contracts).
- Ruff check/format on importing surfaces: clean.
- OpenAPI export: OK; DocumentSummaryModel present; import API paths present; no drift
  vs committed contracts/openapi.json on this clean main tree.
- Static prod/stage config audit: 16/16 (no CONNECT_GROQ_* in stage/prod overlays;
  ClamAV mandatory notes; allow_groq=False; purge-expired-imports scheduled;
  importing.see|change|custom_fields|rollback permissions).

Live production-boundary smokes (this run)
- Prod Settings with empty CONNECT_CLAMAV_HOST: scan() raises ServiceUnavailableError
  (fail closed). PASSED.
- Prod Settings pointing at local ClamAV 127.0.0.1:3310: clean synthetic accepted;
  EICAR returns MalwareScanResult(clean=False, signature=Eicar-Test-Signature).
  Pipeline/summary paths delete object and mark infected when clean is false. PASSED.
- Business-contact notice in UniversalImportWizard: covered by UI unit test. PASSED.

Still not production evidence (blocks GO)
1. No signed-in staging BFF browser QA (picker, history, org switch, 390px, 503).
2. No live Azure OpenAI / Azure Document Intelligence measurement (no prod secrets).
3. Ops must set CONNECT_CLAMAV_HOST in stage/prod cluster; overlays leave it empty
   intentionally (fail-closed until pointed).
4. Infra owner must confirm private universal-imports container access + synthetic
   round trip on the existing storage account.
5. Privacy/ops contractual model + scanner health + release procedure sign-off.
6. Product owner must confirm FR 17 per-batch commit/cancel policy (implemented,
   PostgreSQL rehearsed; awaiting human sign-off).
7. Clinical/patient intake remains separately gated — business contacts only.
8. Apple Vision OCR remains untested on non-macOS hosts (expected skip).
9. Malware scan runs at analyze/summary (not at attach); pending bytes sit in object
   storage until processing — acceptable per current design, confirm with security.

Verdict
CODE/SYNTHETIC GATE: PASS for the production release boundary as implemented on
87f6e34. DEPLOY / PATIENT USE: NO-GO until the outstanding owner controls and
signed-in staging evidence above are closed. Stop rollout on wrong-person,
wrong-dose, missing-page, or eligibility errors per import-release-design.md.

Boundary
Business-contact imports only. Do not upload patient information.
Do not treat this page as a signed release.
