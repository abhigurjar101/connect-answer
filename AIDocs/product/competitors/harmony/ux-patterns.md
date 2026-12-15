# Harmony: UX patterns worth learning from

The ideas behind Harmony's screens, separated from their look. Each pattern says what it is, why it works, and where it appears. How Connect Answer AI should use each one is in [lessons-for-connect-answer-ai.md](lessons-for-connect-answer-ai.md).

## Trust patterns: show the work

| # | Pattern | What it does | Why it works | Seen at |
|---|---|---|---|---|
| P1 | **Source beside result** | Document on the left, AI findings on the right, on every review screen | The person checks without switching screens | 04:23, 11:27 |
| P2 | **Citation on every value** | A locate icon per field; click → viewer jumps to the page and highlights the exact words, handwriting included. A Citations toggle shows or hides the boxes. | Proof is one click away, so the person trusts or fixes in seconds | 05:59, 06:18, 11:27 |
| P3 | **Score per field and per table cell** | 1–5 chip, green at 5, amber below | The eye goes straight to the weak values | 04:35, 05:58 |
| P4 | **Second AI that names the problem** | "Review agent score 2/5 · Flagged for review" with numbered issues and the document's real text; also cross-document conflicts (two addresses on SWO and F2F) | A score alone says "check"; a named issue says what to check | 04:43, 05:39 |
| P5 | **"NOT FOUND" instead of blank** | Missing values are labelled; they have no citation icon | A blank looks like a bug; "not found" is information | 04:35 |
| P6 | **Uncertainty banner** | "The engine was unsure — confirm before approving", with the reason and what the person must decide | The AI says when it is guessing, in plain words | 00:56 |
| P7 | **Matches and decisions** | Per entity (branch, doctors, PCP, facility, payers): from the fax ↔ use match / create new / skip, with alternatives ("choose from 3 matches") | The person sees what else it could have been, not just the pick | 07:17 |
| P8 | **Consequence line on every choice** | "No branch will be linked"; "Primary payor unset; coverage cannot be billed" | Each option says what will happen, so there are no surprises | 07:17, 07:37 |
| P9 | **Signal behind a suggestion** | "6.8 mi from patient zip" | The reason for a pick is visible, not hidden in a score | 07:17 |
| P10 | **"Why" on every automatic pick, plus Override** | "AUTO-PICKED · Why: device class Mobility → PRIORITY 2" | Rules applied silently feel like magic; a why line makes them checkable | 07:37 |
| P11 | **Decision counter that gates the action** | "13 decisions · 1 needed · 9 use match · 3 skipped"; "All decisions must be resolved before Approve" | The person knows how much is left and cannot miss one | 07:04 |
| P12 | **Integration health inside the choice** | "'Create new policy' is unavailable — InsuranceCreate is down. Pick a match or skip." | Failure is explained where it matters, and the option is disabled | 07:37 |
| P13 | **Provenance after the fact** | "What Harmony did: created patient, opened SO, wrote 2 notes, uploaded 4 documents"; "Harmony updated this" badge; deep links | After automation, anyone can see what the AI changed | 17:47 |

## Work-management patterns

| # | Pattern | What it does | Seen at |
|---|---|---|---|
| P14 | **Stage board** | Kanban by workflow stage with counts, filters and search; cards with assignee, tags (new/existing patient, device), progress | 05:23, 16:38 |
| P15 | **Claim on open** | Opening a task assigns it to you and marks it In Progress | 04:15, 06:52 |
| P16 | **Action column in the inbox** | Before anyone opens a document, the list says what the AI will do ("New-patient intake" / "Existing-patient intake") | 14:39 |
| P17 | **Fix the split before extraction** | Patients × document types × pages, with an Unclassified bucket, add, rename, delete | 03:57 |
| P18 | **Versioned stages** | "Document Extraction v5"; agents "run the approved active version" | 16:38, 18:19 |
| P19 | **Archive / Skip / Approve everywhere** | Same three exits on every task; Skip moves on without writing | all tasks |

## Outbound patterns

| # | Pattern | What it does | Seen at |
|---|---|---|---|
| P20 | **Preview the real outgoing document** | The doctor request is rendered as the actual fax, updating as you edit | 10:01 |
| P21 | **AI-written reason per missing item, editable** | Each requested document says why it is needed for this order | 10:01 |
| P22 | **Reference number + QR on outbound faxes** | The returned fax can be matched to the request and the order automatically | 10:01 |
| P23 | **Recipient from the record** | The fax number comes from the facility record, with "other number" as the exception | 10:01 |
| P24 | **Drafted verification note** | Eligibility becomes a ready-to-save note ("22 of 49 fields filled"), with a preview and Copy | 08:17 |
| P25 | **Records vs payer, side by side** | What we have on file next to what the payer returned, in the payer's own words | 08:17 |

## Weak spots in their UX

- **A click per stage.** About eight approvals per intake, each in its own queue. Approve was greyed out in most frames, so the person must touch every stage.
- **No single view per patient or order.** The board shows tasks, not intakes; the story of one order is spread over stage tasks. There is no timeline.
- **Hidden dependence on the EHR.** Write-back failures surface as "Brightree is down" inside the review.
- **Dense, small type** on the extraction screen; many "NOT FOUND" cells on supply lines.
- **Name tooltips on cards** because names are cut off; small but telling.
