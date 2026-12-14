# Harmony: the intake pipeline, screen by screen

How a fax becomes a patient and an order in Harmony, then gets qualified, verified and authorized. Timestamps are mm:ss in the demo recording. The patterns behind these screens are pulled out in [ux-patterns.md](ux-patterns.md).

## The shape of the flow

```
Fax / email / upload
  → Inbox (classified: type, device, new vs existing patient)
  → Document splitting & classification   [person approves]
  → Document extraction                   [person approves]
  → EHR intake check: matches & decisions [person approves → patient + sales order written]
  → Benefits review (eligibility)         [person approves → verification note written]
  → Missing information request fax       [person sends]
  → Qualification (payer criteria)        [person approves]
  → Prior auth review (submit + track)    [person approves]
  → Done marker ("what Harmony did")      [person approves / archives]
```

Each stage is a column on the intake board and a task screen of its own. A person opens a task (which assigns it to them), checks the AI's work, and approves. Approve writes that stage to the EHR. Every task screen has **Archive**, usually **Skip**, and **Approve**.

Stage names carry versions that differ by tenant ("Document Extraction v5", "Brightree Intake v4"), so each workflow stage is a versioned definition.

## 1. Inbox (14:39, 01:41)

![Unified inbox](screenshots/01-unified-inbox.jpg)

- One list for fax, email and manual upload. "Upload" button, search, and an "Unprocessed First" toggle.
- Columns: Received, Status (Done / Canceled), Type (Patient Intake, Prior Auth Decision…), Device (PAP, "+1 more"), **Action** ("New-patient intake" / "Existing-patient intake"), From, To, Subject.
- The Action column says what the AI decided to do with the document before anyone opens it.
- The mailbox agent (proposal) also routes non-intake mail: records requests, remittances and prior auth letters go to the right person, and junk and duplicates are set aside.

## 2. Intake board (05:23, 16:38)

![Intake board](screenshots/02-intake-board.jpg)

- Kanban, one column per stage with a count: Document Classification, Document Extraction, Brightree Review, Benefits Review, Missing Information Request, Qualification, Prior Auth Review, Done Marker.
- Card: received time, assignee, patient name and DOB, status pill (Review, In Progress, Completed), tags (New patient, Existing patient, PAP), progress bar.
- Filters: Received, DOB, Assignee, Tags, Status; search by patient, DOB or assignee.
- One card is one task in one stage, so the same patient can appear in several columns at once. Cards move between columns live as stages finish.
- Opening a task claims it: the assignee becomes you and the card shows In Progress.

## 3. Document splitting and classification (01:29, 03:57)

![Split review](screenshots/03-split-review.jpg)

- "Reviewing Splits" has four panes: **Patients** (with an "Unclassified" bucket), **Document types** (Standard Written Order with its date, Face to Face Note, Sleep Test Report, Supporting Medical Records… with page counts), **Pages** (thumbnails), and the viewer.
- The person can add a patient or a document type ("+ New"), rename, delete, and move pages before anything is extracted.

## 4. Document extraction (04:23–06:38)

![Extraction with citations](screenshots/04-extraction-citations.jpg)

- The fax is on the left ("VIEWING SOURCE Document", page n of N, rotate, zoom), with faint green boxes around every extracted value. "Extracted data" is on the right, with a **Citations** toggle.
- Sections: Patient (first, last, middle, suffix, DOB); Primary and Secondary payer side by side (company, plan, plan type, policy #, group #, group name); Standard Written Order (order date, signature present, signature date); Provider (name, NPI, credentials); Ordering facility; beneficiary name and MBI; ICD-10 codes as chips; CPT codes.
- **HCPCS line table:** HCPCS, quantity, description, specifications (e.g. seat width 18 in, pressure 13 cmH2O, "1 per 90 days"). Every cell has its own score. There is a "+ Add row".
- **Hovering a field** shows three controls: citation, edit (pencil), score chip (1–5; green at 5, amber below).
- **Clicking a citation** jumps the viewer to the page and highlights the exact words, handwriting included (handwritten "K0003" in the margin, the date beside a signature, a facesheet's insurance line).
- An empty field says **"NOT FOUND"** and has no citation icon.
- A "Routing" section picks the EHR instance (for customers with more than one Brightree).

### The review agent (04:43)

![Review agent score](screenshots/05-review-agent-score.jpg)

Clicking a low score opens "Review agent score 2/5 · Flagged for review" with named issues, for example "The description field 'CPAP' is not verbatim" and "The agent truncated the text", each with the document's actual text. A second AI grades each field against the extraction instructions. In the narration they add that it flags conflicts across documents, such as two different patient addresses on the SWO and the face-to-face note (05:39).

## 5. EHR intake check: matches and decisions (00:56, 07:04–07:57)

![Matches and decisions](screenshots/06-matches-and-decisions.jpg)

- Header: "BRIGHTREE INTAKE CHECK", patient, age, DOB, a "New patient" or "Exists in Brightree" pill, "View full referral PDF".
- **Decision counter:** "13 decisions · ⚠ 1 needed · ✓ 9 use Brightree · 3 skipped", plus "All decisions must be resolved before Approve".
- **Uncertainty banner** when the engine is unsure: "The engine was unsure — confirm before approving. No sales order history on file — reviewer decides whether this is a new order or a follow-up."
- **"Extracted from the referral"**: read-only reference of everything the agent took from the fax, tagged "Scanned from fax".
- **Missing information** box: "Complete — no missing information detected — every required document, signature, and demographic field is present."
- **Existing patient:** a read-only EHR record with tabs (Demographics, Providers, Payors, Orders, Notes) to compare against.
- **One card per entity:** Branch office, Ordering doctor, Referring provider, PCP, Facility, Primary and Secondary payor. Each card has *From the fax* (or *Suggested*) on the left and choices on the right:
  - **Use match** (the EHR record, with NPI, address, phone)
  - **Create new from fax**
  - **Skip**, with what it means ("No branch will be linked", "Primary payor unset; coverage cannot be billed")
  - Extras: "Search all 31 branches", "Choose from 3 matches", and a **signal** for the suggestion ("6.8 mi from patient zip").

![Auto-pick with Why, and ICD editor](screenshots/07-auto-pick-why-and-icd.jpg)

- **Auto-picked values say why:** "PRIORITY 2 · AUTO-PICKED · Why: device class 'Mobility' → AccountGroup 'PRIORITY 2'", with an Override drop-down.
- **Integration status in the choice itself:** "'Create new policy' is unavailable — Brightree InsuranceCreate is down. Pick a match or skip."
- **Diagnosis codes editor:** ICD-10, description, sequence, delete. The person reviews and reorders before anything is written.
- Approve writes the patient and the sales order to the EHR.

## 6. Benefits review / eligibility (08:17)

![Benefits review](screenshots/08-benefits-review.jpg)

- Status pills: "Coverage active", "Prior auth required · 5 items". The request row (payer, member ID, group, relationship, NPI, items, diagnoses) is tagged "Checked automatically".
- **From your records** (pre-verified: sales order, policy, insured, branch, level, relationship, method) next to **Verified from payer** (plan type, effective date, term date, coverage, co-pay and coinsurance in the payer's own words).
- **Verification note**, drafted automatically ("22 of 49 fields filled"), with Review and Note preview tabs and Copy note.
- "Approve writes the reviewed note; Skip continues without a Brightree write."
- Proposal scope for this agent: active coverage and the right payer on new and resupply orders, deductible and coinsurance, including MyCGS and Noridian, written back to the EHR.

## 7. Missing information request (09:33–10:03)

![Missing information request fax](screenshots/09-missing-info-request-fax.jpg)

- The left pane is a **live preview of the outgoing fax**: "DOCUMENT REQUEST – PLEASE RETURN BY FAX", "SIGNATURE NEEDED – ATTENTION: [physician] (NPI)", a grid (to, patient, from, return fax, ordering physician, diagnosis, insurance, items ordered with HCPCS), then **"We need the following documents"**, each with an AI-written reason. The footer has a **QR code and a reference number** ("HMY-…", assigned on send) so the returned fax can be matched to the order. Page 2 is a "Confirmation of Order" for the physician to sign.
- The right pane: recipient fax taken **from the facility record** (or another number), sender organisation, cover note, a checklist of missing documents with editable reasons ("Face-to-face clinical note — the packet lacks a recent F2F note for home oxygen"; "Detailed written order — missing the prescriber's signature and date"), "Add a document to request", and CMN details printed on the confirmation page.
- Sent through RingCentral. Buttons: Archive, Skip, **Send request**.
- They also regenerate a detailed written order for the doctor to sign (10:13). The proposal adds that the agent "chases the doctor's office until it arrives".

## 8. Qualification (11:16–11:59)

![Qualification criteria](screenshots/10-qualification-criteria.jpg)

- "Order qualification · **Qualified**", a short narrative of why (mobility limitation, cane or walker insufficient, home assessment, upper-body strength, complete SWO with signature date, face-to-face timing, duration of need), and the HCPCS chip.
- **Criteria** as an AND group ("AND Satisfied · K0001"). Each policy question shows a check, "Satisfied", a paragraph of evidence quoting the fax, and citation chips ("Document 1, page 14") that jump to the page and highlight the words.
- The rules behind this screen are in [qualification-rules.md](qualification-rules.md).

## 9. Prior auth review (12:37–13:28)

![Prior auth tracker](screenshots/12-prior-auth-tracker.jpg)

- Cards: Coverage (insurance, plan, member ID); Equipment requested (device, HCPCS, supplies, diagnosis, prescriber); Payer contact (department, phone, fax).
- **Required documents 6/6** with a progress bar and dated items: SWO, face-to-face note, supporting test results, prior equipment history and same-or-similar, demographics, insurance card.
- **Status timeline:** Documents collected → Submitted to payer → Under review → Decision (Approved).
- Browser agents submit on the payer portal and check status daily (12:46–13:21). Proposal scope: build the PAR, submit it, track it until the payer decides, record the decision on the order.

## 10. Done marker (17:47)

![Done marker](screenshots/13-done-marker.jpg)

- Patient card with an "In Brightree" badge and "Open patient in Brightree"; sales order with a **"Harmony updated this"** badge and "Open SO in Brightree".
- **"What Harmony did":** "Created new patient #…, opened SO #…, wrote 2 notes, uploaded 4 documents."
- Completion note and status. Archive / Approve.

## What is not in the flow (as seen)

- No activity timeline per patient or order; history is spread over stage tasks.
- No questions-over-the-document chat.
- No patient-facing step in the demo (texting or calling the patient). The site's no-code example shows a voice agent calling the patient to schedule.
- No resupply flow was shown, though the proposal names resupply verification.
