# Harmony: agents and automation

What runs behind Harmony's screens: the named agents, the browser agents that drive other systems, the studio that builds them, and the no-code agent builder on their site.

## Agents as the product

Harmony sells agents, one per job, each priced on its own (see [pricing-and-commercials.md](pricing-and-commercials.md)):

| Agent | Job (from the proposal and site) |
|---|---|
| Mailbox / Triage+ | Sorts every incoming fax and email by type; sends patient faxes to intake; routes records requests, remittances and prior auth letters to the right person; sets junk and duplicates aside |
| Intake | Splits faxes, sorts each page to the right patient, finds or creates the patient in the EHR, creates the order, attaches the documents |
| Qualification | Checks the order against payer rules (Medicare LCD); flags missing paperwork (written order, face-to-face notes, tests); chases the doctor's office until it arrives |
| Insurance verification / Benefits verification+ | Confirms active coverage and the right payer on new and resupply orders; checks deductible and coinsurance, including MyCGS and Noridian; writes the result to the EHR |
| Prior auth | Builds the PAR, submits it to the payer, tracks it until a decision, records the decision on the order |

The proposal's promise for low confidence: one person supervises, and the FAQ asks "What happens when an agent isn't sure?" (the answer was not in the text we have). In the demo the answer is the review task with its uncertainty banner and Approve gate.

## Browser agents (18:19–18:20)

![Browser agents](screenshots/14-browser-agents.jpg)

- Registry: "Browser agents for your account. Runs execute the approved active version."
- Columns: agent, target system, active version, enabled toggle, last run, versions; actions "Edit in Studio" and "Delete". A **"Writes data"** badge marks agents that change another system.
- Agents seen:

| Agent | Target | Notes |
|---|---|---|
| Brightree Login | web-generic | not active |
| Brightree Medicare Eligibility | brightree | v2 active |
| Brightree PO Create | brightree | v7 active, writes data |
| Brightree PO Pull | brightree | v8 active, last run "succeeded · 51d ago" |
| Brightree Receive | brightree | v4 active, writes data |
| DMEPDAC rental | web-generic | v1 active |
| myCGS Same and Similar | mycgsportal.com | v2 active |
| Parachute Fax Pull | dme.parachutehealth.com | v3 active |

- A "Runs" page lists executions.
- Prior auth status is checked daily by browser agents on payer portals (12:46–13:21).

## Agent studio (18:32–19:40)

- Chat on the left ("Harmony RPA Agent", "Session live"), live remote browser on the right, and a generated file tab (`new-workflow.ts`).
- The person types in plain English ("go to brightree login"). The agent drives the browser with visible tool calls (`browser_exec`, `browser_snapshot`), describes what it sees, and asks for what it needs (username, password, "2FA/TOTP secret if applicable").
- Suggestion chips: "Turn this into a workflow", "Parametrize the login credentials". "Save & Propose" creates a version for approval.
- The remote browser runs on a third-party browser service (Kernel branding visible).

**Caution:** they store the portal's TOTP secret so the agent can pass two-factor without a person (19:10–19:42). That removes the second factor in practice. It is a security risk and may break payer portal terms. Any equivalent in Connect Answer AI needs a security decision first.

## No-code agent builder (website)

"Combine our document, browser, and voice AI into an agent for any workflow, described in plain English."

- Blocks: Document AI, Browser AI, Voice AI, Condition, Delay.
- Example flow: trigger "New referral arrives by fax" → Document AI extracts patient, order and payer → Browser AI verifies coverage on the payer portal → Voice AI calls the patient to schedule → Browser AI creates the order in the EHR.
- States: Live / Test run / Deploy.

## Workflow engine

- Durable execution with retries (15:17 narration).
- Stages are versioned per tenant ("v1"–"v5"); separate dev and prod tenants.
- A Debug menu and a Processes menu exist; neither was opened.

## Voice

Benefits and prior auth by phone were announced as coming soon (08:55). The site's builder includes a Voice AI block. Nothing was shown working.

## Learning loop

The proposal includes "weekly agent updates from your team's corrections": staff edits on review screens feed improvements. How (prompt changes, fine-tuning, rules) was not shown.
