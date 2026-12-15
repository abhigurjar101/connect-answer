# Reading design

Status: agreed direction, 15 Dec 2026. Nothing here is built yet. Read [README.md](./README.md) first for the summary.

## Goals

1. Read faxed DME orders as accurately as possible, handwriting included.
2. Give word positions exact enough to highlight just a value on the review screen.
3. Keep the cost per page low enough to read every document a tenant receives.
4. Keep PHI inside the approved Azure boundary. No outside hosted service, not even for research (see open decision 7 in the README).
5. Never accept a value the page does not support.

## What exists today

- **Port.** `DocumentReader.read(data, content_type) -> DocumentText` in `backend/src/connect/integrations/ports.py`. `DocumentText` holds pages, each page holds lines, and each line holds its text, a `PageBox` (fractions of the page) and a `confidence` (the lowest score of its words). The port does not interpret what it reads. Intake, payables (invoices), billing (EOBs), compliance and knowledge all use it.
- **Engine.** `integrations/documents/azure.py` calls Azure DI `prebuilt-layout`, API version 2024-11-30, on every page, with the optional paid barcode add-on. It keeps only lines: it **drops word boxes, selection marks (checkboxes) and the handwriting flag**, all of which the service already returns.
- **Page sorting.** `ModelPageSorter` (`modules/intake/infrastructure/model_sorter.py`) asks a language model for each page's kind (cover sheet, new order, signed form, remittance and so on) from the OCR text.
- **Field reading.** In `modules/intake/application/reader.py` two `FieldReader`s propose values. `ModelFieldReader` reads the OCR text. `PageImageReader` looks at page pictures and is never given the words, so an OCR mistake cannot carry into both readings. A value is kept only when its `quote` is found in the OCR lines of that page (`domain/extraction.py`, `locate` and `quoted_lines`).
- **Evidence match.** `quoted_lines` lowercases, collapses spaces and then needs an **exact substring match**. The highlight is the box around the matched lines, so **highlights are as wide as whole lines**, and the evidence score is the lowest line confidence.
- **Pages.** `documents/pages.py` draws pages with PDFium and stretches fax pictures whose dots are not square (`_square`). `documents/text.py` reads a PDF's own text layer, without positions, for search only.

Two things follow:

- **OCR text is the source of truth for evidence.** The page-picture reader may read handwriting better than OCR does, but its value is thrown away (`quote_not_on_page`) when OCR misread a single character of it. OCR accuracy on handwriting, and how strict the match is, directly limit how many fields are filled automatically.
- **We pay for Layout on every page** and keep less than Read alone would give us.

## The pipeline

```text
fax / PDF / TIFF / upload
        |
 0. Triage (local, free)            page-routing.md
    - own text layer?  -> words and boxes from PDFium, no OCR
    - blank?           -> skip
    - duplicate?       -> skip, link to the first copy
        |
 1. Azure DI Read on every remaining page
        |
 2. Page sorter labels each page's kind (already runs today)
    - cover sheet, junk          -> stop
    - order form, checklist,
      signed form, table page    -> 3
    - notes, letters, other      -> keep Read
        |
 3. Azure DI Layout on those pages (checkboxes, tables)
        |
 4. Field readers propose values (words reader + page-picture reader)
        |
 5. Evidence check against OCR words      "Evidence matching" below
    - found exactly, confident     -> may be accepted automatically
    - found loosely or weak words  -> review, with the highlight
    - not found                    -> escalate once (6), else review or empty
        |
 6. Escalation (bounded, once per page)
    - re-read with Layout plus the high-resolution add-on
    - check the quote again; the page-picture reading is kept as an alternative
        |
 7. Review screen: word highlights, the OCR reading, alternative readings,
    the engine that read each word; corrections become labelled data
```

Principles:

- **One engine's positions per page.** Two engines' coordinates disagree slightly and highlights drift. A second engine may replace the *text* of a line it re-read inside that line's box, and the line records which engine read it.
- **Positions come from a detector-style OCR engine** (Azure DI today). Vision-language models read well but place words poorly and can invent text. They propose values and alternatives; they are never the source of positions or the only evidence.
- **Clean-up does not touch the evidence.** We fix rotation and non-square fax dots only. Denoising, thresholding and super-resolution can erase faint handwriting or invent strokes; if the benchmark shows a variant helps, it is used as a second reading input, never as the page the reviewer sees.

## Changes to the port (additive, with defaults)

```text
PageWord      text, box: PageBox, confidence: float | None
PageLine      + words: tuple[PageWord, ...] = ()      # empty when an engine gives none
              + handwritten: bool | None = None
              + engine: str = ""                      # set only when a second engine re-read the line
PageMark      box: PageBox, selected: bool, confidence: float | None   # checkboxes
PageContent   + marks: tuple[PageMark, ...] = ()
              + engine: str = ""      # e.g. "azure-di/prebuilt-read/2024-11-30", "pdf-text"
              + skipped: str = ""     # "blank" or "duplicate:<page>" when triage skipped it
DocumentReader.read(data, content_type, *, pages=None, detail="text")
              # detail="form" asks for checkboxes and tables (Layout); pages limits the call
```

`engine` ties every value to the engine and version that read its page: model registry (item 20) and evidence (item 21), applied to OCR. Every new field is optional, so the current callers and the golden test data keep working unchanged.

## The router

`RoutedDocumentReader` in `integrations/documents/`, built in each module's `composition/<module>/wiring.py`. It implements `DocumentReader`, so callers do not change; they receive more detail.

- **Triage and Read** happen inside the router (steps 0 and 1).
- **Layout by page kind** (step 3) sits in the intake application, because the page kind comes from intake's page sorter. Intake calls `read(..., pages=[...], detail="form")` for the pages that need it. Other modules that always want forms (payables invoices, billing EOBs) pass `detail="form"` from the start.
- **Engines are adapters** under `integrations/documents/`: `azure.py` (Read and Layout, one adapter with a model setting), `pdf_text.py` (text layer with positions), and later, only if the benchmark justifies it, `paddle.py` or `vlm_lines.py` calling the `intelligence` host over the internal network. None of them stores anything.
- **Settings** go per tenant and per document type through tenant config (item 26): the Layout policy, the escalation thresholds and an escalation cap per document. Metering (item 29) counts pages per engine and model, so OCR cost is visible per tenant.

## Evidence matching

Today one wrong character drops a correct value. The new match works on **words**, not lines, and records how strong the match was.

| Strength | Rule | Can be accepted automatically? |
|---|---|---|
| `exact` | The quote's words equal a run of consecutive OCR words, after lowercasing and collapsing spaces | Yes, if the words are confident and the field's rules pass |
| `folded` | Equal after the field type's folding: for identifiers, dates and codes, treat `- / .` as one separator and fold look-alike characters (`O`/`0`, `I`/`l`/`1`, `S`/`5`, `B`/`8`, `Z`/`2`) | Yes for identifiers that also pass their check (NPI check digit, MBI format, valid date); otherwise review |
| `loose` | Names and free text within a small edit distance (at most 1 edit per 6 characters, at most 2), word-aligned | No. Review, with the highlight and both readings shown |
| none | Not found, or **two or more places on the page match about equally** | No. Escalate once, then review or leave empty |

Rules:

- The highlight is the box around the matched **words**, not their lines.
- The evidence score is the lowest confidence of the matched words, not of the whole line.
- A field type's rules (date ranges, NPI check digit, MBI and HCPCS formats, ICD-10 code exists) catch errors. They **never fill in** a value or choose between two readings on their own.
- Two readers agreeing raises review priority, not trust. Their errors can be correlated (both read the same smudge the same way).
- Each field type declares the strongest match it needs for automatic acceptance. Patient identity, diagnosis and equipment start at `exact`, or `folded` with a passing check.

This needs protected scenario tests: a wrong value is never accepted automatically; a `loose` match always goes to review; an ambiguous match is never evidence.

## Escalation

A page, or only its weak lines, is escalated when:

- many words fall below the calibrated confidence threshold (set by the benchmark's calibration table), or
- lines marked handwritten have low confidence, or
- a reader proposed a value whose quote is not on the page (`quote_not_on_page`).

Escalation runs **once per page** and the cap per document keeps cost bounded:

1. Re-read the page with Layout and the high-resolution add-on (price to confirm), then run the evidence check again.
2. If the quote is still not found, the field goes to review with the page-picture reader's value shown as an **alternative reading**, never filled in as the answer.
3. Later, only if the benchmark justifies it: crops of weak lines go to a self-hosted handwriting reader in the `intelligence` host, inside each line's box.

The first reading and every alternative are kept.

## Storage

- Each engine run on a page is kept whole (words, boxes, confidences, marks, engine and version), alongside the fax's reading as today. Re-reading a page adds a run; it does not overwrite.
- The database holds the **evidence for accepted and reviewed fields** (page, word positions, match strength, engine), not a row per word. At 250,000 pages and about 300 words a page, a row per word is 75 million rows a month for data that is only ever read a page at a time.
- Page images and readings follow the fax's retention and deletion rules. Nothing goes to logs.

## Failure

- If the second engine or escalation fails, keep the first reading.
- If the primary fails, raise `DocumentReadError` as today; page-level retry so a failed page does not mean re-reading the whole fax.
- There is no silent fallback to a weaker primary engine: the reader the review screen shows must be known.
- Triage errs towards reading: a page it is unsure about is read, not skipped.

## Page geometry

Boxes stay fractions of the page as the review screen draws it. Every engine adapter and the PDF text path must be checked on rotated PDF pages and on faxes with non-square dots (`_square`), because those are where highlights drift. That check is part of the benchmark.

## What we deliberately do not do

From the outside architecture proposal reviewed in [engines.md](./engines.md#review-of-the-outside-architecture-proposal):

- No new document platform beside the one we have: no separate `document_intelligence` module, queue estate or Redis. The port, the outbox worker and the workflow worker being added carry this.
- No row per OCR word in Postgres.
- No clean-up filters on every page before Azure.
- No large vision model on every page; it reads only pages or regions that need it.
- No language model allowed to fill in a medication, diagnosis or identifier because it looks clinically likely.

## Order of work

| # | Step | Needs | Lane |
|---|---|---|---|
| 1 | Port fields; the Azure adapter keeps words, word confidence, handwriting flag and checkbox marks | Nothing new | amber (intake evidence) |
| 2 | Evidence on words: `exact` / `folded` / `loose`, word highlights, field-type strength; protected scenarios | Step 1 | amber |
| 3 | Triage: text layer with positions, blank and duplicate pages | pypdfium2 and Pillow (installed) | green |
| 4 | Read on every page, Layout by page kind; `engine` shown in the evidence | Steps 1 and 3 | amber |
| 5 | Escalation: Layout plus high resolution on failed quotes; alternatives on the review screen | Step 4 | amber |
| 6 | January benchmark ([benchmark.md](./benchmark.md)) | Steps 1 to 5 for the Azure arms | none |
| 7 | Only if the benchmark says so: a self-hosted second reader in the `intelligence` host | Step 6 | red |

Steps 1 to 5 use only Azure and installed libraries, and can start before January. Steps 1 and 2 give the biggest gain for the least work.
