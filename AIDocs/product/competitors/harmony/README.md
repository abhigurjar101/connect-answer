# Harmony (LeapX AI): competitor insights

Everything we learned about Harmony, written for building the new Connect Answer AI platform. Harmony automates DME intake: fax in, patient and order out, then qualification, eligibility and prior auth. It is the competitor our product manager and clients compare us with.

Status: research notes, collected 9–14 Dec 2026. These notes describe what Harmony does. They are not decisions for Connect Answer AI; the decisions go to `12-Modernization/` or the module docs.

## Read in this order

| File | What it covers |
|---|---|
| [company-and-positioning.md](company-and-positioning.md) | Who they are, what they sell, who buys it, integrations, security, claims |
| [intake-pipeline.md](intake-pipeline.md) | The flow screen by screen: inbox, split, extract, EHR match, benefits, missing information, qualification, prior auth, done |
| [ux-patterns.md](ux-patterns.md) | The reusable UI ideas: citations, scores, review agent, matches and decisions, "Why" lines, intake board |
| [qualification-rules.md](qualification-rules.md) | How payer coverage rules (Medicare LCDs) are stored, edited and published |
| [agents-and-automation.md](agents-and-automation.md) | Named agents, browser agents (RPA), the agent studio, the no-code agent builder, voice |
| [analytics-and-sales-opportunities.md](analytics-and-sales-opportunities.md) | Their dashboards and the upsell finder |
| [pricing-and-commercials.md](pricing-and-commercials.md) | Price per agent, included volumes, overage, setup, ROI pitch (from a real proposal) |
| [lessons-for-connect-answer-ai.md](lessons-for-connect-answer-ai.md) | What to adopt, what to do better, what to avoid, and where we already lead |

Screenshots are in [screenshots/](screenshots/), numbered in pipeline order.

## Harmony in one paragraph

Harmony is a layer of AI agents on top of the DME's system of record (Brightree, Bonafide, NikoHealth, Parachute). It keeps no patient record of its own. Each intake stage is done by an agent, then a coordinator opens the task, checks the AI's work next to the fax, and clicks Approve, which writes that stage into the EHR. Every extracted value links to the exact words on the fax, carries a 1–5 score, and a second "review agent" names the problems. Every match (doctor, branch, payer) shows the alternatives and what each choice would do. Behind the screens: durable workflows with retries, browser agents that drive payer portals and the EHR, and Metabase analytics. They sell per agent, per month, with included volumes.

Related notes, 14 Dec 2026: the patient conversation after the order is [../neru-health/README.md](../neru-health/README.md). The industry frame around both is [../../industry/omnichannel-intake/README.md](../../industry/omnichannel-intake/README.md).

## The one-line lesson

Harmony earns trust by showing its work before it writes. Connect Answer AI aims to write on its own and bring only exceptions to a person. That only works if every automatic action is just as visible afterwards: what the AI did, why, the evidence on the page, the alternatives, and a one-click change.

## Sources

| Source | What it gave us | Date |
|---|---|---|
| Recorded Harmony sales demo "Harmony X Nyika and Greg" (Teams, 23 min) | Every screen. 184 frames reviewed, one per screen change; narration transcribed. Timestamps in these notes are mm:ss in that recording. | Recorded 4 Sep 2026, reviewed 9 Dec 2026 |
| useharmony.ai (homepage and /book-demo/) | Positioning, named agents, segments, integrations, security badges, outcome claims | Read 9 Dec 2026 |
| Harmony proposal "Harmony Agents for Majors Medical — Proposal v2 11.2026" (PDF) | Agent line-up, pricing, included volumes, ROI model, sample analytics | Nov 2026 |
| Web search (trade press, competitor round-ups) | Third-party mentions and similarly named products | 9 Dec 2026 |
| Legacy gap analysis in the MyOfficeAnswer repo: `AIDocs/Module/Fax/Brain Stroming/competitor-harmony-demo-analysis.md` and `competitor-harmony-gap-report.html` | The legacy-app comparison (G1–G15) that these notes extend | 9 Dec 2026 |

## Rules for these notes

- **Internal only.** The proposal is commercial material meant for another DME, and the screenshots come from a sales demo. Do not publish or share them outside the company.
- **Record behaviour, never copy material.** Build our own screens from the ideas; do not copy their layout, wording or look. See [lessons-for-connect-answer-ai.md](lessons-for-connect-answer-ai.md).
- **No PHI.** Patient names and IDs in the screenshots were blurred where they were headers. The rest is Harmony's own demo data (files named "demo-packet-redacted", IDs like "DEMO-ORD-1002"). The proposal's patient names are its own sample data.
- **Vendor claims are claims.** Accuracy, touchless rates and ROI figures come from Harmony with no method given. They are marked as claims wherever they appear.
