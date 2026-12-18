# Import release decision | 17 December 2026

The user approved this design on 17 December 2026 for implementation and synthetic
testing. This is not authorization to deploy or process patient data.

The existing business-contact importer is not a clinical record system. Task 16981
requires a no-patient-information notice. MODEL_REQUIREMENTS.md §5 excludes hosted
OCR outside the approved Azure boundary for production patient data. The new Groq
fallback and the Azure-only production test disagreed at baseline.

## Approved boundary

1. Keep the existing import contract. Restore the business-only notice. In staging
   and production, use only the configured metered Azure model for imports; with no
   approved model, decline cloud inference. Do not select Groq via the shared Azure
   fallback. Make the production scanner mandatory before processing uploads.
   Keep local Groq testing available only with synthetic files. Never use patient
   files to validate the rollout. Do not change credentials, production resources,
   the schema, or sign-in.
2. Make summarization an explicit choice independent of confirming leads. Summaries
   must not automatically run on history views or stage patient rows for campaigns.
   Restrict summary responses to the current organization and job, with no caching,
   no document text in audit events, and no processing after expiry. Flag any
   unread pages, incomplete model answers or partial extracts for human review.
3. Keep clinical use disabled until the clinical owner approves an intake-only
   workflow separate from lead imports, roles, retention and evidence requirements.
   Privacy and operations owners must confirm contractual model approval, encryption,
   scanner health and release procedures. Any new endpoint, PHI storage, permission
   or migration needs its own design review.
   Stage/prod document summary stays extractive-only unless
   `CONNECT_IMPORT_LLM_SUMMARY_ENABLED=true` (clinical LLM opt-in). Local synthetic
   testing may still wire models without that flag.    Lead-import jobs refuse clinical document types on summarize (use `summary_only`
   instead) and fail analyze when staged content looks clinical even if a referring
   clinician email is present. Contact-list OCR imports that are not clinical-typed
   still work. Mapping/OCR (and local/opt-in summary LLM) may still see bytes before
   those refuses when models are configured; stage/prod summary LLM stays off by
   default via `CONNECT_IMPORT_LLM_SUMMARY_ENABLED`.

## Acceptance and rollout

- Given Groq-only settings, when production import inference is requested, then no
  Groq request is sent. Given approved Azure settings, then the metered adapter wins.
- Given a missing production scanner or expired file, when processing is attempted,
  then no content reaches a model. Given a summary-only request with synthetic data,
  then no lead, message, change snapshot or custom field is created.
- Given any supported file, when an incomplete preview is returned, then omissions
  are visible. Given a new selection, the previous summary disappears.
- Verify with regression tests, isolated tenant databases, independent review,
  signed-in staging QA and the factory gate. Release only after owner sign-off.
  Stop rollout on any wrong-person, wrong-dose, missing-page or eligibility error;
  disable summary features and restore the prior approved application build.
  Do not downgrade released migrations.

## Release note for import users

If an import exceeds the configured row limit, split the file or batch and try
again. This applies across files and worksheets, including JSON Lines, vCard and
HTML contact lists. Previously the importer could drop the last records without
warning. Check source and preview counts before confirming a re-import.

## Review follow-up | deployment decisions outstanding

- Storage: the storage module default containers are now `tenant-files` and
  `universal-imports` (importer default). Changing just the account URL still
  cannot create a missing container on an already-applied account. Before release,
  the infrastructure owner must apply or confirm the private container and verify
  application and worker read/write/delete access, retention and a synthetic round
  trip. Do not change the existing container name without accounting for previously
  stored jobs. Measure cold-client overhead.
- Provider: website concierge Groq fallback is now local-only; stage/prod common.env
  no longer ships CONNECT_GROQ_*. Shared azure_model defaults allow_groq to false so
  patient hosts cannot inherit Groq. Separate provider approval is still required
  before any non-local Groq use. No concierge rollout is approved here.
- Cancelling an unfinished upload does not erase it. A best-effort cancel on navigation
  cannot cover a terminated browser or disconnected client. Verify scheduled purge.

## FR 17 / 20 — cancellation: per-batch checkpoints (implemented, awaiting sign-off)

The 251-contact PostgreSQL rehearsal paused a queued commit after the first 250
writes. An independent session still read `queued` and zero leads, and its cancel
request could not lock the job (55P03), so cancellation was never accepted.

Implemented from the recommended option, under the "fix everything" instruction.
The earlier design note had not approved a transaction policy, so a person must
confirm it. The worker applies at most 250 rows per delivery. Each delivery
commits its rows, change records and refreshed progress counts, then queues the
next delivery in the same transaction (`offset` in the outbox payload). The
relay still owns the commit; nothing commits inside a handler. Cancel locks the
job row, waits for a committing batch, marks the job cancelled and stops later
deliveries, including redeliveries. Applied rows stay visible with their change
records. A cancelled job that applied rows can use the existing separately
authorized, conflict-checked rollback; later edits and opt-outs are preserved.
Earlier batches of the same job are excluded from matching later rows.

**Alternative not taken:** one atomic commit with abort on cancel.

Acceptance: after batch one another session can observe
progress and request cancellation. If accepted before batch two, no row 251
is applied, including after redelivery. Reconcile the approved first-batch
outcome, audit records and absence of outbound messages. Test late cancellation,
worker restart, retry, concurrent confirmation, explicit rollback and edit
preservation. Verified against PostgreSQL: batch-one progress is visible to another session, cancel before batch two applies no row 251 (including after redelivery), and rollback of the cancelled job reverts the 250 rows. A replay of the first delivery after that batch has committed applies the remaining row once and does not duplicate leads. Cancelling after the import has finished leaves the completed job and its saved rows unchanged.
