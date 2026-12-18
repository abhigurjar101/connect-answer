# Connect Answer | Import and document-summary release test

Copy the following prompt into a fresh coding-agent session at the repository root.

> Act as a release QA engineer. Test the current working tree of Connect Answer, including
> untracked import and summary files, against REQUIREMENTS.md FR 1–25, ACs, MODEL_REQUIREMENTS.md
> and AGENTS.md. Record the revision, dirty paths, environment, test versions and evidence for
> every result. Do not deploy, commit, change approval gates, use real patient/customer files,
> print secrets, or send production data anywhere. Only use generated synthetic files, isolated
> tenants, a throwaway PostgreSQL instance and a local mail sink. Get human approval for red
> designs before implementation. Separate lead imports (business contacts only) from synthetic
> medical summaries. Never confirm a medical document as a sales lead.
>
> 1. Inventory extensions from the upload validator, picker, parser and summary reader. Compare
>    them automatically. Generate actual encodings, not renamed files: CSV, TSV, TAB, TXT,
>    XLS/XLSX/XLSM/ODS, JSON arrays/JSONL/NDJSON, XML, VCF, DOCX, PDF, HTML/HTM, RTF, MD,
>    PNG/JPG/JPEG/WebP/TIF/TIFF/BMP/GIF, and ZIP. Track any newly accepted format too.
>    Document unsupported HEIC, DOC and unreadable/locked/empty inputs as explicit refusals.
>    For each business fixture, create a job, upload through JSON and raw routes, list, summarize before
>    analysis, analyze, inspect each staged row and verify the summary remains available. Test
>    the byte and row limits, multi-file and multi-sheet jobs, late columns, mixed ordering,
>    merged cells, accented text, UTF-16, missing fields, and multi-file archives.
>    Separately encode a synthetic discharge note in every extension, use summary_only and
>    assert the exact negation, dose, timing and booking status with zero rows staged. Treat
>    fixed-reader image cases as transport and display tests, not recognition evidence.
>
>    **Database-backed batch.** Run
>    `uv run --frozen pytest backend/tests/integration/test_universal_import_db.py -k summary_only_http_batch`
>    against a disposable tenant. Use the application routes, role lookup and temporary storage.
>    Submit every extension twice in one job: first raw, then Base64 using the same
>    accented filenames but different note values. Assign a unique synthetic dose to
>    each upload. Request summaries in reverse order. Check each file ID, checksum,
>    filename, exact facts and number of mentions against the source (the Word
>    fixture repeats the note in a table). Reopen the database and reconcile one
>    summary metadata event per file with no staged rows, lead changes, sends,
>    custom fields or outbox work. A summary-only job must reject analysis. Repeat
>    through the signed-in staging BFF separately; local identity is simulated.
> 2. Given a synthetic referral, prescription, discharge note, lab or imaging report with
>    known facts, verify critical facts against the original, including negation, dose/unit,
>    exact dates, allergies, deferred tests and requested versus completed follow-ups. Include
>    a single-line note, a long chart with key facts on its last page, low-contrast rotated
>    scans, mixed native/scanned PDF, multiple TIFF frames, overlapping names and contradictory
>    notes. Interleave native subject headings with scanned orders and corrections in PDFs
>    and ZIPs. Remove an OCR page: the next order must stay under the right subject. Test
>    display bounds at 160, 400, 700 and 1,200 characters, including a 50 mg value at the
>    boundary. No string may turn into a different dose. Check missing-page and shortened
>    preview notices. Score omissions, unsupported facts, record mixing and numeric changes separately.
>    No invented clinical fact or unmarked partial result is acceptable. Check human-review
>    labels. Label mocks, OCR, live AI, extractive and manual review separately. Simulate
>    timeout, rate limiting, model refusal, malformed JSON, disabled AI and unavailable OCR;
>    verify bounded retries, readable failures and no mislabelled extracts.
>
>    **Recognition control (no fixed transcripts).** Print four lines on a 1200 x 480
>    white image in 46 px Arial: "No pneumonia.", "ExampleMed 50 mg daily.",
>    "Review in 7 days.", "Not booked." Use each of the eight image suffixes, a
>    scan-only PDF, a native heading and scan on separate PDF pages, the same heading
>    and image on one page, a two-frame TIFF, a ZIP containing the scan, a faint PNG
>    (gray 174, four-degree skew), a 90-degree JPEG without orientation metadata, and
>    a four-page interleaved PDF (Alpha, 50 mg order, Beta, stop order). Use a selectable
>    heading longer than 40 characters. Test no reader and heading-only recognition too.
>    In the deterministic suite, repeat the heading with wrapped text, trailing spaces
>    and CRLF, directly and inside a ZIP. Expect one heading and the whole order.
>    A native line ending in "5" must not remove a scanned line containing "50 mg".
>    Run through summary-only API and narrow-screen browser. Score ordered words and
>    numeric values against each original; do not count a partial warning as a pass.
>    Clear the result and re-upload the rotated file upright as a separate recovery.
>    Record extra pages read for logos or pre-existing text layers, model usage and
>    latency. Separate any offline reference reader from the deployed Azure reader.
>
>    **Word scans.** Put the four-line PNG alone in a DOCX. In another DOCX,
>    alternate typed subject headings and separate inline JPEG paragraphs: Alpha,
>    ExampleMed 50 mg daily, Beta, Stop ExampleMed today. Repeat inside a ZIP.
>    Check that each order stays with its subject, all four facts remain visible,
>    and the reader receives just the embedded pictures. Repeat with no reader.
>    Reject unreadable image-only inputs; never return a filename as a summary.
>    Combine a readable scan with cropped, adjacent, legacy, header, footer and
>    table drawings. Check counts for omitted drawings and incomplete previews.
>    Test nine pictures per Word file and two such files inside a ZIP. Verify
>    the eight-section cap and explicit warnings. Check that cropped-out content
>    is not submitted. Repeat with the approved Azure reader before release.
> 3. For business fixtures verify preview, editable mappings, custom-field approval, saved
>    profile reuse, all four conflict policies, incremental reimport and deduplication across
>    files and existing records. For each policy introduce a matching lead both before preview
>    and between preview and confirmation. Verify skipped and unresolved matches do not enrich
>    blank fields. Remove the selected merge target before confirmation: no new lead or
>    change record may appear. Reconcile skipped counts and the low-confidence OCR filter
>    with the API. Confirm twice and concurrently, inspect actual DB rows and outbox.
>    Check stopped records and existing values, no outbound sends, rejected CSV,
>    partial retry, cancellation, history, rollback with later edits, and downstream search,
>    filter, reports and templates. Exercise both inline and real worker paths. Use the
>    existing tenant isolation, permission, audit, retention and fixture suites. Confirm the
>    approved storage, scanner, provider, metering and human-review settings with their owners.
>
>    **Commit boundaries.** Submit 251 distinct business contacts named Demo1 through
>    Demo251, using corresponding numbered addresses at alpine.example. Compare the
>    preview, commit and change IDs across the 250-row boundary. A contact inserted by
>    this job must not become a new fuzzy conflict for a later chunk or retry. Preserve
>    exact and normalized ID checks, stop status and external matches. Change both
>    filename and source name, reverse rows and columns, then verify 251 duplicates
>    and zero additional writes to leads. In memory and PostgreSQL expect one mapping
>    profile with the original ID, new name, latest headers and usage count two.
>    Add one distinct contact and enrich a blank city and
>    title on the last existing contact. Manually change that city. Compare dry-run and
>    actual rollback: preserve the edit, restore the blank title, remove only the new
>    contact and confirm the other 250 records are unchanged. Check for extra outbox work.
>
>    **Cancellation between batches (FR 17, 20).** In a separate disposable tenant,
>    repeat the 251-contact job with inline analysis and queued confirmation. Use
>    the `relay_case` fixture in `backend/tests/integration/test_import_relay.py`.
>    Wrap `LeadTargetAdapter.apply_batch` only in the test: call the real method
>    first, then pause once after the first 250 writes, before the next cancellation
>    check. From another session read status and visible lead count. Use a test-only
>    `SET LOCAL lock_timeout = '2s'`, request cancellation with the coordinator and
>    commit or roll back that session. Resume the relay and inspect the job, leads,
>    audit and change records in a fresh session. A lock timeout is not acceptance.
>    Require visible progress and cancellation without waiting for all writes. After
>    accepted cancellation, row 251 must stay unapplied even after redelivery. Get
>    explicit product approval for how to handle the first 250 rows. Do not treat
>    a successful pre-start cancellation as proof of mid-commit cancellation.
>
>    **Retention and retries (FR 23).** In a disposable tenant, create two expired
>    uploads and one unexpired control. Use temporary storage, fail one delete once,
>    commit and reopen the database after each pass. Expect 1, 1, 0 acknowledged
>    deletions. Clear expired raw row payloads on the first pass. Keep only the failed
>    file's key for retry. Verify active bytes, key and payload are unchanged. For an
>    expired summary-only upload, overlap two database transactions and roll back the
>    first after the file is gone. The second must skip the claim. A subsequent pass
>    must reconcile the missing object exactly once. Test missing storage settings in
>    stage and prod with synthetic configuration: do not accept local disk or a no-op.
>    Verify the real scheduler, private container, soft deletion, versions and eventual
>    removal with operations in authorized staging. Measure lock time, backlog and
>    retries during storage delays. Ask owners to reconcile previously lost references;
>    do not delete historical objects based only on missing database keys.
> 4. In the signed-in staging browser, use the actual file picker and drop area. Verify each
>    summary is visibly associated with the right file, including after a failed table parse,
>    retry, refresh, history, changing organization, and reset. Check keyboard and small-screen
>    operation. Compare the picker accept list with all 28 fixtures, run a keyboard-initiated
>    batch, drop an accented filename at 390 px width, check raw-upload truncation warnings
>    and simulate one 503. History must not automatically regenerate summaries. For
>    business-only files test 99, 100, 101 and multi-page filtered results. Check that
>    ties in row numbers across sheets never repeat or omit IDs across pages. On the last
>    filtered page edit, cancel, then skip the only row. Verify navigation recovers,
>    filter counts remain accurate, a failed page fetch is retryable, and confirmation
>    reconciles all pages, not just visible rows. Record
>    development bypass separately. Measure elapsed time, memory and error
>    count at normal, boundary and concurrent loads in an authorized isolated environment;
>    compare against release SLOs agreed before testing. Never load-test hosted providers.
> 5. Configure CONNECT_TEST_DATABASE_URL on a disposable server with a unique
>    CONNECT_TEST_DB_PREFIX (do not log credentials). Start with
>    `uv run --frozen pytest backend/src/connect/modules/importing backend/tests/unit/test_importing_api.py backend/tests/unit/test_import_release_boundary.py backend/tests/unit/test_groq_integration.py backend/tests/unit/test_fixture_scan.py backend/tests/integration/test_universal_import_db.py backend/tests/integration/test_import_relay.py -q -rs`
>    and from `ui` run `pnpm --filter @connect/main-web exec vitest run src/features/importing`.
>    Reproduce defects first; apply small fixes in scope with regression tests. Run the
>    `uv run --frozen python scripts/factory/verify.py` and
>    `uv run --frozen python scripts/factory/lanes.py`, DB/migration rehearsal, OpenAPI export and client
>    drift checks, UI gate and independent review. No deselection or relaxed acceptance.
>    In an isolated copy run `uv run --frozen python scripts/build/export_openapi.py`
>    and `pnpm --filter @connect/api-contracts generate` from the root. Compare the
>    schema and all relative paths and contents in `ui/packages/api-contracts/src/generated`
>    to the candidate, including untracked models, allowing only CRLF/LF normalization.
>    Do not run the cleaning generator over user work or stage files to pass a Git check.
> 6. Deliver a dated, searchable PDF with the tested build, format matrix, expected versus
>    observed results, commands, before/after counts, resource measurements, severity, fixes,
>    remaining risks, owners, retest instructions and rollback plan. Reopen the PDF and check
>    pages, text and layout. Say NO-GO for any unresolved blocker, unverified required control,
>    missing approval or skipped critical scenario. Never equate an HTTP 200 with accuracy,
>    a fake with a live provider, or local success with production approval.
