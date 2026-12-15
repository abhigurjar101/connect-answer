# January benchmark: confirm the engine on our own faxes

Status: plan, 15 Dec 2026. It decides O-06. General OCR benchmarks do not transfer to 204×98 faxes with handwriting filled into printed forms, so only this benchmark settles the engine.

## Questions it answers

1. How many fields does today's pipeline fill correctly, and how many wrong values does it accept?
2. How much do word-level evidence and the new matching (`exact` / `folded` / `loose`) add, with no new engine?
3. Does page routing (Read first, Layout by page kind) lose checkboxes or tables compared with Layout everywhere?
4. Does any second reader add 3 points or more on handwritten fields?
5. Could any self-hosted engine replace Azure as primary, at equal accuracy and lower total cost?

Questions 1 to 3 need no new engine and come first.

## Data: no PHI leaves the subscription

- **Set A, synthetic but realistic, about 300 pages.** Blank order forms from our 30 to 40 most frequent referral sources, filled by staff with invented patients (the generator used for `intake_golden.py`). About half by hand, by at least 10 writers. Sent through a real fax line at standard (204×98) and fine (204×196) resolution, with some skewed, re-faxed, dark and duplicated pages, blank backs and cover sheets. No PHI, so it can live in the repository as an evaluation set.
- **Set B, real faxes, about 200 pages, inside the subscription only.** Labelled by staff in the review screen; the corrections from item 23 already give ground truth. The runner runs in our Azure environment, reads from tenant storage and writes only aggregate numbers. No page, text or label leaves, and nothing is committed.

Ground truth per page: page kind; each line's text with a print or handwriting tag; word boxes for the fields; checkbox states; expected field values (the shape of `intake_golden.py`); whether a field is genuinely unreadable.

Every page is also tagged with a difficulty category, and results are reported per category:

| Category | Examples |
|---|---|
| Clean print | Standard typed DME forms |
| Poor print | Faint, noisy, low-resolution faxes |
| Normal handwriting | Readable block letters and cursive |
| Difficult handwriting | Overlapping, inconsistent, abbreviated |
| Extremely difficult | Barely readable notes |
| Mixed | Printed forms with handwritten entries (the common case) |
| Checkboxes | Ticked, empty, crossed out, ambiguous |
| Complex | Tables, several orders, multi-page referrals |

Writers and senders are kept apart between any tuning data and the test data, so thresholds are not tuned on the pages they are judged on.

## Arms tested

| # | Arm | Why |
|---|---|---|
| 1 | Today: Layout on every page, line-level exact match | Baseline |
| 2 | Layout, word-level evidence with `exact` / `folded` / `loose` | The gain with no new engine |
| 3 | Triage + Read + Layout by page kind, word-level evidence | The planned pipeline; must equal arm 2 at lower cost |
| 4 | Arm 3 + escalation (Layout plus high resolution on failed quotes) | Is escalation worth its cost |
| 5 | Azure Content Understanding with our field schema | Managed alternative for letters and notes |
| 6 | Azure OpenAI vision extraction alone (no OCR evidence) | Measures what the evidence check saves us from; never a production option |
| 7 | PaddleOCR PP-OCRv5 as primary | Self-hosted primary candidate |
| 8 | Arm 3 + PaddleOCR detection plus TrOCR on weak handwritten lines | Self-hosted second reader |
| 9 | Arm 3 + a 7B open vision-language model (Qwen-VL family) on weak lines | Self-hosted second reader |

Every engine runs inside our subscription. Open models run on one GPU VM (NC T4 or A10), downloaded from the official source with pinned versions and the licence checked (Apache 2.0, MIT or BSD only).

All arms run through the real `read_text` with today's field readers, so the numbers are field numbers, not OCR numbers.

## Measures

| Measure | Why |
|---|---|
| **Field accuracy end to end**: values accepted by the evidence check and correct, per field | The number that matters |
| **Wrong values accepted automatically** | Must not rise. A wrong value is worse than an empty one |
| Reported separately for patient identity, diagnosis and equipment | An overall score can hide the hard fields |
| Handwriting field accuracy, per difficulty category | Where engines differ |
| Unreadable fields correctly marked unreadable | Honesty on the hardest pages |
| Character and word error rate, print and handwriting separately | Explains the field numbers |
| Checkbox state accuracy | DME orders are mostly checklists |
| Routing: checkbox and table pages sent to Layout; pages wrongly skipped | Targets in [page-routing.md](./page-routing.md#what-routing-must-achieve-checked-in-the-benchmark) |
| Highlight quality: the box covers the value's words (IoU of 0.5 or more), including rotated pages and non-square fax dots | Review screen goal |
| Confidence calibration: error rate per confidence band, per field type | Sets escalation and auto-accept thresholds |
| Seconds per page (median and 95th percentile) | Throughput at bursts |
| Cost per 1,000 pages at 50k, 250k and 1M pages a month, including idle GPU time and the hours to run it | Cost goal |

## Decision rule

- **Adopt the planned pipeline (arm 3)** if it matches arm 2 on field accuracy and checkbox accuracy, accepts no more wrong values, and costs less.
- **Adopt a self-hosted primary** only if its field accuracy is within 1 point of Azure, it accepts no more wrong values, its highlights are as good, and its total monthly cost at the expected volume is lower, including the time spent running it.
- **Adopt a second reader** only if it lifts handwriting field accuracy by at least 3 points without raising wrong values accepted.
- **Content Understanding** is adopted for a document type only if it beats our own field readers on that type under the same evidence rule.
- No arm goes to production without the critical-field results (identity, diagnosis, equipment), the security review and the protected scenarios passing.

Otherwise Azure DI stays primary and the result is recorded in `decisions.md` against O-06.

## Owners and timing

| Step | Owner | When |
|---|---|---|
| Blank forms collected, set A filled and faxed | Product owner, intake staff | First half of January |
| Set B labelled in the review screen | Intake staff | First half of January |
| Runner and arms 1 to 4 | Engineering | Ready before set A |
| Arms 5 to 9, GPU VM | Engineering | Second half of January |
| Results and O-06 decision | Architect, product owner | End of January |
