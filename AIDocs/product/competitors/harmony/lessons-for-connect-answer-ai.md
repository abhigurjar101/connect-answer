# Harmony: lessons for Connect Answer AI

What the new platform should take from Harmony, what it should do better, and what it should avoid. These are recommendations from the research, not decisions. Decisions belong in `12-Modernization/` (D-NN / O-NN) or the module docs.

## The core difference

| | Harmony | Connect Answer AI (intended) |
|---|---|---|
| Where data lives | In the customer's EHR; Harmony is an overlay | We are the system of record |
| When a person acts | Before every write, once per stage (about eight approvals) | Only on exceptions; AI employees work end to end |
| Trust comes from | Seeing every value and match before it is written | Must come from seeing every action, its evidence and its alternatives after it is done, with a one-click change |
| Failure mode | Integration down, slow queues, a click per stage | Silent wrong writes if the AI's work is hidden |

Do not copy the approve-every-stage model. Copy the **evidence**. An autonomous AI employee needs Harmony-grade transparency more than Harmony does, because nobody checked before it wrote.

## Adopt (build these into the platform, not bolt them on)

1. **Grounded extraction with citations.** Every extracted value keeps a reference to page, line and box in the OCR output. Store it with the value. The viewer highlights it on click. This is a data-model decision: if the AI read loses coordinates, no screen can bring them back. (P1, P2)
2. **Score per field plus a named-issue checker.** A second pass grades extraction and names problems, including conflicts across documents (two addresses, two DOBs). Show the issues, not just a number. (P3, P4)
3. **"Not found" as a first-class state** that drives missing-information requests. (P5)
4. **Matches and decisions as a record.** For every entity the AI resolves (patient, doctor, facility, branch, payer, product), store what came from the document, the candidates with scores, the pick, the signal behind it, and the alternative actions with their consequences. The review screen and the audit trail both read from it. (P7–P10)
5. **"Why" on every rule-based pick, with Override.** (P10)
6. **Provenance on the record.** "Set by the AI employee" markers on patient and order fields, and a per-intake "what the AI did" summary with links. (P13)
7. **Integration health in the UI.** When a downstream system (payer portal, fax line) is down, the option says so and is disabled. (P12)
8. **Outbound documents previewed as sent**, with a reference number and QR so replies match the order automatically. (P20–P23)
9. **Eligibility as a verification note:** our record next to the payer's answer, in the payer's words, saved as a note. (P24, P25)
10. **Qualification rules as versioned data:** a decision table (which requirement set applies) and an AND/OR tree (is it met), written as plain-language questions that double as AI prompts and review labels; draft, publish, scope. See [qualification-rules.md](qualification-rules.md).
11. **Prior auth as a tracked case:** required-documents checklist and a status timeline.
12. **Business analytics, not just AI throughput:** time to ready-to-ship, touchless %, revenue waiting on paperwork, facilities that send incomplete packets, payer approval and rejection reasons, per-stage time, exception rate.
13. **A stage board for supervisors**, showing every intake by where it is, with claim-on-open. (P14, P15)

## Do better than Harmony

| Harmony's limit | Our answer |
|---|---|
| A click per stage | Autonomous by default; a person sees one card only for the one thing that needs them, with the evidence inline |
| Story spread over stage tasks; no per-order view | One workspace per order (and per patient): documents left, what the AI did right, next step on top, full timeline |
| Board of tasks | Board of intakes (one card per order), with the stage as a column |
| Rules maintained by the vendor | Tenant-editable rules on top of platform rule sets, with test cases per rule and an approval before publish |
| Write-back fragility (EHR down) | We own the record; downstream calls are retried by the durable workflow, and failures surface as exceptions with a reason |
| No questions over documents | Chat over the documents with page references |
| Patient left out | Patient outreach (text, voice) as part of the flow: confirm details, missing info, scheduling |
| Learning as a service ("weekly updates from corrections") | Corrections captured as structured feedback on each field and decision, measured per tenant, feeding prompts, rules and evaluation sets |
| Upsell "in the making" | Opportunities from diagnoses × coverage rules, reusing the qualification rule data |

## Avoid

- **Storing payer portal two-factor secrets** to bypass MFA. Needs a security and legal decision; default is no.
- **Unproven headline claims.** Publish our own measured numbers (touchless %, time to ready-to-ship) from the analytics, with the method.
- **Copying their screens.** Our UI keeps the classic Connect Answer layout users know (owner direction, Dec 2026) with a modern design system. Take the ideas, not the look.
- **Empty analytics tiles.** Ship fewer charts that always have data.

## Pricing signals for our own model

- Harmony prices per agent per month with included volumes and overage, plus setup per agent (see [pricing-and-commercials.md](pricing-and-commercials.md)). Five agents list at $8,075 a month.
- Buyers compare against staff cost ($46k a year per intake person in their model) and denial losses.
- For AI employees priced per role, this is the comparison a buyer will make. Our usage meters per tenant (tokens, calls, documents) should map to the same units: faxes, orders, verifications, auths.

## Where Connect Answer already leads (from the legacy comparison)

- System of record: no write-back stage and no per-click EHR API cost.
- More automation end to end: patient and order created, insurance matched, eligibility tried, qualification run, order routed, patient contacted, without stage approvals.
- One-stop routing to a person instead of a task per stage.
- A later fax re-runs qualification on the same order.
- Durable orchestration (parity with their "durable execution").
- Questions over the fax through chat.
- Richer qualification insights (prescription expiry, sleep study AHI/RDI, face-to-face timing, Epworth) than their criteria list showed.

## Mapping to the legacy gap list

The legacy-app gap report ranks the same findings as G1–G15 (MyOfficeAnswer `AIDocs/Module/Fax/Brain Stroming/competitor-harmony-demo-analysis.md`). For the new platform, the items to design in from the start are G1 (citations), G2 (scores and issues), G3 (matches and decisions), G4 (qualification evidence), G13 (provenance), G5 (board), G6 (outbound fax with reference), G7 (verification note), G10 (rules as data) and G12 (analytics). G8 (prior auth), G9 (same-and-similar) and G15 (voice) are strategic and need their own module designs.
