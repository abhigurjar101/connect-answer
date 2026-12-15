# Page routing: which pages are read, and how

Status: agreed direction, 15 Dec 2026. Part of [design.md](./design.md).

The aim is the highest accuracy at the lowest cost per page. Before a page is read we know very little about it. After a cheap Azure Read we know a lot. So routing happens in two steps: free local checks first, then a decision made from what Read found.

Libraries: `pypdfium2` and `Pillow`, both already installed. No new dependency for steps A and B.

## Step A: local triage, before paying Azure

Runs on every page, in process, in milliseconds. It errs towards reading: a page it is unsure about goes to Azure.

### A1. The PDF already holds its text

Emailed or uploaded PDFs made on a computer (EMR exports, typed letters, portal printouts) contain their own text. PDFium gives each character and its box, which is exact and free.

Trust the text layer only when all of these hold:

- The page has at least about 30 characters of text.
- The text is **visible**. Scanner "searchable PDFs" put an invisible, often poor, OCR layer over a picture of the page. A page that is one full-page picture with invisible text is treated as a scan.
- The text **covers the visible ink**. Render the page small, mark the dark pixels, and check that at least 90% of them fall inside character boxes. This catches pages where part of the content is a picture (a stamped signature, a pasted scan, a handwritten note on a printed PDF).

If any check fails, the page is a picture and goes to Azure. Pages that pass get `engine = "pdf-text"`, with word boxes built from the character boxes.

Faxes never pass: a fax is always a picture, even when the text on it was typed.

### A2. Blank pages

Render in grayscale at about 100 dpi, ignore a band at the top for the fax header line (the sending machine's name, number and page count printed on every page) and a thin margin, and count dark pixels. Below about 0.2% of the area, the page is blank and skipped.

The thresholds are set on set A of the benchmark. A skipped page is still stored and still shown in the fax viewer, marked "blank, not read".

### A3. Duplicate pages

Senders often fax a page twice, or re-send the whole fax. Make a small fingerprint of each page (downscale to 16 × 16 grayscale, compare neighbouring pixels: a 256-bit difference hash) and compare:

- **Within one fax:** a page that matches an earlier page closely (Hamming distance of 4 bits or less) is skipped and linked to the first copy.
- **Across faxes from the same sender in the last few days:** not skipped. The fax is flagged as a possible re-send, so staff do not create a second order. UCSF Health added the same check after go-live ([industry-research.md](./industry-research.md)).

A3 is cheap insurance; the benchmark tells us how often it fires.

## Step B: Azure Read on every remaining page

Read returns words, word boxes and confidences, and marks handwritten text. It costs about $1.50 per 1,000 pages. Its text feeds the page sorter, search, and the words reader.

## Step C: page kind decides on Layout

`ModelPageSorter` already labels every page from its OCR text (`cover_sheet`, `new_order`, `authorization_reply`, `signed_form`, `records_request`, `remittance`, `payer_letter`, `marketing_junk`, `other`). We reuse it; there is no new classifier.

| Page kind | Form signals on the page | Action |
|---|---|---|
| `cover_sheet`, `marketing_junk` | any | Stop. Keep the Read text for search |
| `new_order`, `signed_form`, `authorization_reply` | present | **Layout** |
| `new_order`, `signed_form`, `authorization_reply` | absent (chart notes, letters) | Keep Read |
| `remittance` | any | Layout (tables) |
| `records_request`, `payer_letter`, `other` | present | Layout |
| `records_request`, `payer_letter`, `other` | absent | Keep Read |

**Form signals** come from the Read result, with no extra call:

- The page matches a known form template of that sender: the tenant config lists, per referral source, the fingerprint words of their order forms (for example "Detailed Written Order", "Length of need", "HCPCS").
- Box characters in the text (`☐ ☑ ☒ □ ■`, `[ ]`, `( )`, runs of `Y N`).
- Form wording: "check all that apply", "qty", "length of need", "CMN", "SWO", "DWO", "HCPCS".
- Table shape: many short lines whose left edges line up in three or more columns.

When unsure, choose Layout. A missed checkbox is worse than $10 per 1,000 pages.

The router records each page's kind, signals and decision. A reviewer changing a checkbox field on a page that was not read with Layout is a routing miss. Those misses tune the signals, and later can train a small in-process classifier (no GPU).

## Later, only if the numbers say so: Layout without Read first

A page bound for Layout pays for Read too ($11.50 per 1,000 pages instead of $10). An image-only check (small square contours and ruled lines, with OpenCV) could send obvious form pages straight to Layout. It saves about $1.50 per 1,000 Layout pages, about $110 a month at our volume, and adds a dependency and a way to miss pages. Not worth it now.

## Cost model

List prices, to confirm on the Azure pricing page; commitment tiers lower them. Volume: 250,000 pages a month.

| Strategy | Per month |
|---|---:|
| Layout on every page (today) | $2,500 |
| Read on every page, Layout on 50% | $1,625 |
| **Read on every page, Layout on 30%** (planning case) | **$1,125** |
| Read on every page, Layout on 30%, after 10% of pages are skipped as blank or duplicate | about $1,010 |
| Read on every page only | $375 |

Escalation adds Layout plus the high-resolution add-on on a small share of pages; the cap per document bounds it. PDFs with their own text cost nothing to read.

The real Layout share, skip rate and escalation rate come from the benchmark and then from metering per tenant (item 29).

## What routing must achieve (checked in the benchmark)

| Measure | Target |
|---|---|
| Pages with checkboxes or tables that were sent to Layout | 98% or more |
| Pages wrongly skipped as blank or duplicate | none in set A, none in set B |
| Text-layer pages whose words match the visible page | 100%; any miss tightens A1 |
| Share of pages sent to Layout | measured; planning case 30% |
