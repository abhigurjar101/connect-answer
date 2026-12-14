# Minimising human review

"Human in the loop" is the phrase every vendor uses. The products do four different things with it. Connect Answer's intended shape — a person sees only the exception, and every automatic action stays visible afterwards — is the one Tennr and Niko's voice resupply are selling, and the one Harmony's demo does not do.

## Four postures in market

| Posture | What the person does | Who | Risk if it is wrong |
|---|---|---|---|
| Approve every stage | Opens the task, checks, clicks Approve, and only then does the write happen | Harmony's demo. About eight approvals on one intake | Safe and slow. The person is the product |
| Check the extraction, then save | AI never commits. Low confidence is left blank rather than guessed. The person confirms and saves | NikoHealth AI Fax, as of their 24 Nov 2026 article | A faint fax becomes a blank field, which is the right failure. Throughput is still "typing becomes checking" |
| Autopilot on a dial | A step commits with no review once its measured accuracy clears a bar the customer sets. Other steps stay reviewed. Sampling continues after go-live | Tennr | A wrong field writes through. The control is the measurement, not the click |
| Commit a narrow confirmation | The conversation itself creates the order when the patient confirmed item, quantity, and address. Anything else transfers to a person, live | Niko Voice AI resupply. Neru's demo behaves this way; Neru's terms still require review | A wrong item ships. The mitigation is a small whitelist of fields and a stored yes |

Nobody credible is selling "the model is always right, turn review off". The argument in market is **which steps have earned it**, and **who checks the checkers**.

## Tennr's dial

Trey Holterman, Tennr's CEO, in an interview published 21 Aug 2025 (Healthcare AI Guy): confidence thresholds are set with the customer. His example, which he offered as an illustration: demanding something like 99% confidence might automate about 20% of the work; accepting something like 97% might automate closer to 50%. Some customers keep the bar high. Others let Tennr run wherever it beats their human baseline. The customer controls the dial, and Tennr shows the trade-off.

The December 2025 DME bulletin states the part most "human in the loop" products skip. A person reviewing the model is not a safety net if nobody reviews the person. Tennr's description of Autopilot:

1. Define correctness for each operation.
2. Collect a yes/no judgment on whether the model's output was right.
3. Sample both the model's work and the reviewer's work, so drift and reviewer bias stay visible.
4. Turn Autopilot on for a step only after both are proven to the confidence that step needs.
5. Keep measuring after it is live. The customer can turn a step back off without calling the vendor.

Performance Home Medical's case study (a respiratory and sleep supplier, told by Tennr) uses that control. Comparing August–October 2025 with the same months in 2024, Tennr says they processed 18% more orders with 29% fewer staff on that process (65% more output per person), cut 12 data-entry points, and kept a classification queue of over 17,000 faxes a month inside one hour. The director's quote is about the control: he looks at accuracy and frequency, and at whether a mistake would compound downstream, and he switches Autopilot himself.

Medical Service Company's case study (also Tennr's) says order creation went from about 20 minutes of one person doing the whole job to about 2 minutes of active work, that they run 2.4 million pages a year through Tennr, and that classification accuracy is better than 99%. They describe whole stages with no human touch. Those accuracy and time figures are the vendor's.

## What "high confidence" has to be attached to

A single score on the order is not the dial. The products that commit distinguish:

- **Per field.** Niko leaves the field blank. Our document reader already keeps a value only when its quote is found on the page (`AIDocs/12-Modernization/ocr-design.md`). That is stronger than a score, and it should stay. A score still helps the dial: quote found and high line-confidence can be eligible for Autopilot; quote found and low confidence waits.
- **Per step.** Classification of a page, matching a patient who already exists, eligibility on a clean member id, and a resupply yes are different risks. Tennr turns them on separately. Harmony cannot: every stage waits, so the safe steps subsidise the unsafe ones in staff time.
- **Per channel.** A structured e-prescribe order is a different prior from a handwritten fax. A patient saying "yes, the cushions" on a recorded call is a different prior from a model guessing the item off a face sheet.

## The human is measured too

Tennr's bulletin is the lesson to keep even if we never copy their product. If every low-confidence field goes to a person, and the person's corrections are not sampled, the loop hides two error rates. Our expectations already say a correction is recorded and either improves the system or is escalated (`expectations.md`, self-learning). The industry addition is: sample the fields nobody corrected, because silence is not proof the write was right.

Harmony's "weekly updates from your team's corrections" is the vendor doing that analysis for the customer. The tenant-controlled version is the Autopilot dial: the supplier sees the rate and turns the step on.

## Where a person remains, even in the aggressive products

- The model is unsure, or the quote is missing.
- A required field is empty (Niko's example is the patient's location).
- Two documents disagree (Harmony's review agent).
- The action is clinical: a pressure change, a failed therapy, a request for a respiratory therapist (Neru).
- The action would ship money or equipment and the confirmation is incomplete (no item, no yes, outside the Medicare window).
- The patient or the caller asks for a person, or the call fails.
- Downstream is down. Harmony disables the action and says so. An Autopilot step that writes into a down system should wait, not retry into the void silently.

## What we should not mean by "minimise HITL"

Fewer clicks is not the goal. Fewer unproven touches is the goal. An intake that auto-writes a patient from a faint fax has minimised the person and maximised the denial. Niko's blank-when-unsure and our quote rule are the floor. Tennr's per-step dial, with the reviewer sampled, is the ceiling the industry is selling. Harmony's approve-every-stage model is the one to leave behind, which the Harmony lessons already say.
