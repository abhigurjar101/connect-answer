# Harmony: qualification rules

How Harmony stores and edits the payer coverage rules its qualification agent checks. Seen at 10:44 and 12:01–12:30 in the demo.

![Qualification rules editor](screenshots/11-qualification-rules-editor.jpg)

## Where they live

The Knowledge Base menu has **Qualification Rules** and **Qualification Launcher**. The list has search by HCPCS, a status filter, an HCPCS filter, and columns Scope, Policy version, HCPCS codes, Status, Updated.

## A rule set

- One rule set per coverage policy and version. Example: "Positive Airway Pressure Devices for the Treatment of Obstructive Sleep Apnea", **L33718 v52 · Global · Active · Published version 3**.
- Scope: global (Harmony-maintained) is shown. The `?scope=global` in the URL suggests tenant-scoped rule sets also exist.
- Toolbar: Saved state, undo/redo, Discard, **Publish**. Drafts are separate from published versions.

## The decision table

- **Columns are questions** about the request, for example: what type of PAP request is being evaluated; when the practitioner did the clinical re-evaluation; when the beneficiary switches from E0601 to E0470; how much of the original trial remained; which replacement circumstance applies; which coverage situation supports the accessory.
- **The last column is the outcome:** a requirement set with HCPCS chips. PAP outcomes: initial PAP requirements, continued coverage, late continued coverage, requalification, switch more or less than 30 days.
- "24 decision paths — a request matches exactly one row — selecting an outcome highlights every path that reaches it." "+ New row" adds a path.

## The outcome drawer (12:19)

- Clicking an outcome opens a drawer with its HCPCS codes (add or remove) and a **nested condition tree**:
  - "AND — every condition below must be met (4 conditions)"
  - "OR — at least one condition below must be met (3 conditions)"
- Conditions are plain-language questions, e.g. "Does the sleep test show an AHI or RDI of at least 15 events per hour…".
- "+ Add condition" and "+ Add block" at every level. Code-specific blocks such as "E0470 · AND · Additional — every condition below must be met".

## Operating claims (narration)

- "They go live the next second" after Publish.
- Harmony checks CMS LCD/NCD changes weekly and updates the rules (10:44).
- The proposal's qualification agent "checks the order against payer rules, such as the Medicare LCD" and "flags missing paperwork: written order, face-to-face notes, tests".

## How the result is shown

The qualification task shows each condition as a policy question with Satisfied / not, the quoted evidence and page citations. See [intake-pipeline.md](intake-pipeline.md#8-qualification-1116-1159).

## What this tells us

- The rules are **data, not code**: versioned, published, scoped, editable by a non-developer.
- The table answers "which requirement set applies to this request?". The tree answers "is that set satisfied?". Two layers, each simple.
- Every condition is written as a question a reviewer can answer from the documents. The same text works as the prompt to the AI and as the label on the review screen.
- Not seen: payer-specific (commercial) rule sets, per-tenant overrides in action, test cases for a rule, or who approves a publish.
