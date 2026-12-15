# Document reading (OCR) for fax intake

Status: agreed direction, 15 Dec 2026, for the architect and product owner. It covers base-infra-plan item 25 and open decision O-06. The engine choice is settled for 2027 unless the January benchmark says otherwise. Nothing new is built yet.

OCR (optical character recognition: turning a page picture into words and their positions) is the base that fax intake stands on. Every value intake fills in must be found in the OCR words of its page, or it is thrown away. If the words are wrong, nothing built on them can be right. This folder records how we read pages, why, and how we will prove it.

## The decision in one page

1. **We do not build our own OCR engine.** We build the layer around it: page triage, routing, evidence, review, and learning from reviewers' corrections. Every healthcare platform we studied does the same ([industry-research.md](./industry-research.md)).
2. **Azure AI Document Intelligence (DI) reads every faxed or scanned page.** Read (about $1.50 per 1,000 pages) by default; Layout (about $10 per 1,000 pages) only for pages with checkboxes or tables.
3. **Local triage before Azure, at no cost.** PDFs made on a computer are read from their own text layer, with no OCR. Blank and duplicate pages are skipped. Faxed pages are never read by a local engine: the saving is small and the accuracy risk is real ([engines.md](./engines.md#why-not-read-clean-printed-pages-locally)).
4. **Read first, then decide on Layout.** The page sorter we already run labels each page's kind from the Read words. Order forms and checklists then go to Layout ([page-routing.md](./page-routing.md)).
5. **Fix the evidence join before adding engines.** Keep Azure's word boxes and word confidence, the handwriting flag and checkbox states, which we currently discard. Match quotes against words, with a careful fuzzy match ([design.md](./design.md#evidence-matching)).
6. **A second reader only where a page needs it.** Our existing page-picture reader (a vision model) is the first second opinion. A self-hosted handwriting model on a GPU comes in only if the benchmark shows it adds 3 points or more.
7. **Nothing is accepted on a model's word alone.** A value is accepted automatically only when it is found in the OCR words, the words are confident, and the field's rules pass. Agreement between two models is not enough, because their mistakes can be the same mistake.

At 250,000 pages a month this costs roughly **$1,100 for OCR** (Read on every page, Layout on about 30%), against $2,500 for Layout on every page. That is cheap enough to read every patient and order document instead of choosing which ones to read. Language-model extraction will cost more than OCR.

## Files

| File | What it holds |
|---|---|
| [design.md](./design.md) | The reading pipeline, port changes, the router, evidence matching, escalation, storage, failure, order of work |
| [page-routing.md](./page-routing.md) | How each page is triaged and routed: text layer, blank and duplicate checks, the Read-then-Layout rule, cost model |
| [engines.md](./engines.md) | Every engine considered, Azure DI vs Content Understanding vs Azure OpenAI vs self-hosted, and why we chose as we did; review of the outside architecture proposal |
| [industry-research.md](./industry-research.md) | How eClinicalWorks, Redox, Amazon Pharmacy, Anthem, CDPHP, UCSF, Tennr, Hyperscience, ABBYY and UiPath handle OCR and handwriting |
| [benchmark.md](./benchmark.md) | The January benchmark that confirms or changes the engine choice: data, engines, measures, decision rule |

## Open decisions

| # | Question | Proposal | Owner |
|---|---|---|---|
| 1 | Expected fax pages per month in 2027 | Plan on 250,000; confirm | Product owner |
| 2 | O-06: Azure DI only, or self-hosted as well | Azure DI primary for 2027; self-hosted only as a second reader, and only if the benchmark rule is met | Product owner, architect |
| 3 | Extend the port with words, handwriting flag, checkboxes and engine before January | Yes; no new engine needed | Architect |
| 4 | Read on every page and Layout where needed, or Layout everywhere | Read first, Layout by page kind (about 55% cheaper) | Architect |
| 5 | Benchmark set B on real faxes, inside the subscription, labelled by staff | Yes, aggregate numbers only | Product owner, security |
| 6 | Allowed licences for model weights | Apache 2.0, MIT and BSD only; no GPL, AGPL or revenue-capped weights | Architect |
| 7 | Managed Azure DI service (Microsoft-hosted, reached over a private endpoint), or DI containers on our own compute | Managed service under the Microsoft BAA, after security review; containers only if a client contract demands it | Security |
| 8 | Evaluate Azure Content Understanding for referral letters and clinical notes | Yes, in the benchmark only | Architect |

## Where this connects

- Port: `DocumentReader` in `backend/src/connect/integrations/ports.py`. Adapter: `backend/src/connect/integrations/documents/azure.py`.
- Intake readers: `modules/intake/application/reader.py`, `modules/intake/infrastructure/model_reader.py` (`ModelFieldReader`, `PageImageReader`), `model_sorter.py` (`ModelPageSorter`).
- Evidence check: `modules/intake/domain/extraction.py` (`locate`, `quoted_lines`).
- Other users of the same port: payables (`invoice_reader.py`), billing (`eob_reader.py`), compliance and knowledge. Every change here is additive so they keep working.
- Related research: [omnichannel intake automation](../../product/industry/omnichannel-intake/how-the-automation-is-built.md), [minimizing human review](../../product/industry/omnichannel-intake/minimize-hitl.md).
