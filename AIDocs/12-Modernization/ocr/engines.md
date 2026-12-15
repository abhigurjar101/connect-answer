# Engines considered

Status: 15 Dec 2026. Accuracy figures are from public reports on general documents, not on our faxes; only the [benchmark](./benchmark.md) decides. Prices are list prices to confirm on the Azure pricing page.

## The short answer

For faxes with handwriting, where we need exact word positions and checkbox states, no single engine is best at everything. Detector-style OCR places words precisely. Vision-language models read messy handwriting best but place words badly and can invent text. Our design uses both, each for what it does well: **Azure DI for words and positions, a vision model as a second reader, and our own evidence check between them.** This is the pattern the healthcare platforms in [industry-research.md](./industry-research.md) use.

## The Azure family: what each one does

| Service | What it does | Role for us |
|---|---|---|
| **DI `prebuilt-read`** | Printed and handwritten text, word and line polygons, word confidence, marks text as handwritten. About $1.50 per 1,000 pages | **Primary reader** for every faxed or scanned page |
| **DI `prebuilt-layout`** | Everything Read gives, plus **checkbox state and position**, tables, paragraphs and sections. About $10 per 1,000 pages | Order forms, checklists, tables, escalation |
| DI add-ons | High-resolution reading for small print, barcodes, font style, key-value pairs; each priced separately | High resolution on escalation; barcodes where tenants use them |
| DI containers (v4.0 Read and Layout) | The same models on our own Container Apps or AKS; still billed per page through the Azure resource | Only if a contract demands that no Microsoft-hosted service sees PHI (open decision 7) |
| **Azure Content Understanding** | Schema-based extraction across documents, images and audio, built on DI plus generative models, with field confidence and grounding | Benchmark only: referral letters and clinical notes, where our own field readers compete with it |
| **Azure OpenAI (vision models)** | Reads page pictures and reasons about context | Already our second reader through `PageImageReader` (by way of the product's model port). Never the source of positions |
| DI custom models | Trained on a sender's form layout | Not planned: our senders' forms vary and change; page kind plus Layout covers them |

Microsoft's own guidance draws the same line: DI and Content Understanding are the document services, while building on Azure OpenAI alone means writing the OCR, extraction, confidence and checking chain yourself.

## Every option compared

| Option | Printed text on faxes | Handwriting | Positions | Cost | Hosting | Licence |
|---|---|---|---|---|---|---|
| **Azure DI Read** | Very good | Good for English; marks handwritten lines | Word and line polygons, word confidence | ~$1.50 per 1,000 pages | Managed service, or container on our compute | Commercial, Microsoft BAA |
| **Azure DI Layout** | Same as Read | Same | Same, plus checkboxes and tables | ~$10 per 1,000 pages | Same | Same |
| Azure Content Understanding | Very good | Good | Field-level grounding; word geometry through DI | Per page plus model use; to confirm | Managed service | Same |
| **PaddleOCR 3.x (PP-OCRv5)** | Good; weaker on low-resolution faxes unless tuned | Fair; below Azure on cursive | Line polygons; word boxes approximate | GPU or CPU time | Our container; CPU works, GPU faster | Apache 2.0 |
| docTR | Good on clean print | Weak | Good word boxes | GPU or CPU time | Our container | Apache 2.0 |
| Tesseract | Fair; poor on fax noise | Poor | Word boxes | CPU | Our container | Apache 2.0 |
| TrOCR (handwritten) | n/a: reads one cropped line | Good on clean crops; needs tuning for fax noise | None: needs a separate detector | GPU | Our container | MIT |
| Open vision-language models (Qwen2.5-VL / Qwen3-VL 7B, olmOCR, Granite-Docling, PaddleOCR-VL, DeepSeek-OCR) | Very good | Often the best readers of messy handwriting | **Weak or none**; can invent text | One GPU each, T4 for small, A100 for 7B+ | Our container on a GPU | Mostly Apache 2.0 or MIT; check each model card |
| Surya, MinerU and similar | Good | Good | Good | GPU | Our container | **GPL, AGPL or revenue-capped weights: excluded** |
| Hosted OCR outside our subscription (Mistral OCR, Google, AWS, Mindee cloud) | | | | | | **Excluded: PHI leaves our environment** |

What this means:

- **Positions come from a detector-style engine** (Azure DI, or PaddleOCR or docTR if self-hosted). Vision-language models propose values and are checked against those words.
- **Azure Read is hard to beat on cost at our volume.** One always-on T4 GPU VM costs about $380 a month, the same as roughly 250,000 Read pages, before the work of running it. Self-hosting pays off only at much higher volume, or to replace Layout.
- **For handwriting** the realistic choices are Azure DI, or a hybrid we host: a detector gives line boxes and a handwriting or vision model re-reads only the weak or handwritten crops. The benchmark tests both.

## Why not read clean printed pages locally

The idea: a local engine reads clean, typed pages for free, and only handwritten or hazy pages go to Azure. We considered it and decided against it:

1. **Most DME order pages mix print and handwriting.** A printed form filled in by hand counts as handwritten, so it goes to Azure anyway. What stays local is mostly cover sheets and typed notes, the cheap pages.
2. **You must read a page to know it is clean.** The local engine would run on every page and Azure would run again on the hard ones.
3. **The saving is small.** All of Read at 250,000 pages is about $375 a month. Keeping 60% local saves about $225, less than the upkeep of an OCR container.
4. **Mixing engines on a page makes highlights drift.**
5. **A local misread silently drops correct values**, because the evidence check needs the quote in the OCR words.

The free path we do take is the PDF's own text layer ([page-routing.md](./page-routing.md#a1-the-pdf-already-holds-its-text)): exact, and needs no OCR at all. The benchmark still tests PaddleOCR on clean print. If it matches Azure and volume passes about 1 million pages a month, we look again.

## Review of the outside architecture proposal

On 15 Dec 2026 the team also reviewed an architecture proposal written with ChatGPT ("Next-Generation Fax Intelligence Architecture", 250,000 pages a month, maximum handwriting accuracy). It agrees with this design on most points.

**Taken into this design:**

- Detector OCR supplies the geometry; vision models only give alternative readings, kept alongside the original.
- Every value points to evidence; missing information stays empty; alternatives are kept.
- Bounded escalation with a cap, and the first reading is never overwritten.
- Super-resolution and other clean-up never become the evidence.
- Confidence calibrated from reviewers' corrections, per field type, not averaged across signals.
- Validation catches errors but never makes up a value.
- Handwriting in three levels: normal (primary OCR and checks), difficult (second reader), extremely poor (alternatives plus a person). Unreadable is a valid answer.
- Results reported separately for patient identity, diagnosis and equipment, so an overall score cannot hide the hard fields.
- The PHI boundary question: managed DI is a Microsoft-hosted service reached over a private endpoint, not inference inside our own network. A BAA alone does not settle it; security decides (open decision 7).
- A text layer must be checked against the visible page before it is trusted.

**Changed or left out:**

| Proposal | Our decision | Why |
|---|---|---|
| A new `document_intelligence` module with its own workers, queues (Service Bus, 7 queues) and Redis | Extend the `DocumentReader` port and use the outbox and workflow workers | The platform already has these; a second estate doubles the upkeep |
| A Postgres row per recognised word | Keep each page reading whole; store evidence for fields only | About 75 million rows a month for data read a page at a time |
| Clean-up on every page (denoise, threshold, contrast) before OCR | Rotation and non-square dots only; test variants in the benchmark | Azure does its own clean-up; thresholding can erase faint handwriting |
| Python 3.15 core | Stay on 3.14 (`requires-python >= 3.14`) | Unrelated to OCR; separate decision |
| Delivery in 15 to 22 working days | Steps in [design.md](./design.md#order-of-work); benchmark in January | Labelling real faxes alone takes longer |
| Read and Layout as separate adapters | One Azure adapter with a model setting | Same service, same response shape |
