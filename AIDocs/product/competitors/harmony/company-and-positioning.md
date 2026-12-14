# Harmony: company and positioning

## Who they are

- **Company:** LeapX AI Inc. Product name Harmony; the app calls itself "HarmonyOS Web App". Tagline: "Put care before paperwork."
- **Pitch:** "Agents for every step of the patient journey." The proposal frames it as "A team of AI agents for your intake. One person runs it": staff supervise instead of keying.
- **Operating model:** a review and automation layer on top of the customer's system of record. In the demo: "this is more of a review screen" (00:27). Data stays in the EHR. Harmony reads faxes, proposes each stage, and writes it into the EHR when a person approves.

## Who they sell to

Segments named on the site: DME/HME suppliers, infusion centers, specialty pharmacy, radiology and imaging, physician groups, orthotics and prosthetics. The demo tenant is a DME ("Protech"); its CEO is the site's testimonial (opening locations without hiring intake staff).

## The named agents

| Source | Agents |
|---|---|
| Website | Triage+ ("sorts every inbound fax, referral, and email and routes it to the right queue in seconds"), Intake+, Benefits verification+, Prior authorization+, Qualifications+ |
| Proposal (Nov 2026) | 1 Mailbox agent → 2 Intake agent → 3 Qualification agent → 4 Insurance verification agent → 5 Prior auth agent, then "Order ready to ship" |

Each agent is sold and priced separately; see [pricing-and-commercials.md](pricing-and-commercials.md).

## Integrations

- **Systems of record:** Brightree (demo), Bonafide and Parachute (proposal), NikoHealth (site logos).
- **Fax:** eFax, Faxage (site); RingCentral for outbound faxes (demo).
- **Email:** Outlook.
- **Payer portals:** "any payer portal" through browser agents, e.g. myCGS, Noridian, DMEPDAC (demo and proposal).
- **Analytics:** embedded Metabase.
- **Sign-in:** Auth0. Separate dev and prod tenants, with an org switcher.

## Security and compliance (as stated)

HIPAA, SOC 2 Type II, signed BAA, RBAC, MFA, PHI encryption, audit logs.

One practice to treat with care: their browser agents store the payer portal's two-factor (TOTP) secret so no one has to type the code (19:10–19:42). That is a security question and possibly against payer terms; see [agents-and-automation.md](agents-and-automation.md).

## Go-live and service

- Site: "Share your requirements" → "Watch Harmony process your faxes live" → "Go live". Demo page: "Bring your hardest faxes. We'll run them live and show you what your team gets back."
- Proposal: about 2 weeks per agent, "3 weeks to go live" for the first two. Every agent includes a dedicated engineer, support on Microsoft Teams, weekly agent updates from the customer's corrections, onboarding, HIPAA/SOC 2 with a BAA.

## Outcome claims (vendor-stated, unverified)

| Claim | Where |
|---|---|
| 60% of orders processed autonomously | Website |
| 4 minutes per referral, fax to order | Website |
| 3 weeks to go live | Website, proposal |
| 99.7% extraction accuracy; "our own vision language model trained in-house" | Demo 04:52, 06:22 |
| 70% touchless orders; referral to ready-to-ship 2.4 days (from 6.1); prior auths approved first time 84% (from 68%) | Proposal, marked "Sample data" |
| Denials cut by 50%; 4 of 5 intake staff freed | Proposal ROI model (their assumption, not a measurement) |

## What the demo contradicted or left open

- Approve was greyed out on almost every screen, and every stage had its own Approve. "Approve once" (00:50) is really "approve per stage".
- Several analytics tiles were empty or null (Median Intake Completion "null", Turnaround "No results").
- Benefits data on one screen was labelled "CANNED DEMO DATA".
- Voice AI for benefits and prior auth calls was announced as "coming soon" (08:55), not shown.

## Similarly named products (do not confuse)

"eFax Harmony" is a different product from a different company. HME360 announced a partnership with Harmony AI, which it describes as reading faxed referrals, verifying benefits and qualifying orders. Other tools in the same space: Parachute Health, Tennr, NikoHealth, GenHealth, ReferralMD SmartFax.
