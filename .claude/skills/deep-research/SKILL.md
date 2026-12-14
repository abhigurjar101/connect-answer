---
name: deep-research
description: Writes Connect Answer product research in the Harmony folder pattern under AIDocs/product - a competitor in competitors/ or an industry direction in industry/ - with dated sources, vendor claims marked as claims, and lessons that are not decisions. Use when the user asks for deep research, a competitor study, industry research, or R&D notes for intake, voice, omnichannel, or another product area. Not for factory or tooling research (AIDocs/factory/research) and not for implementing the product.
---

# Deep research

Product research for Connect Answer. The exemplar is `AIDocs/product/competitors/harmony/`. Factory and tooling research stays in `AIDocs/factory/research/` and does not use this skill.

This skill writes notes. It does not change product behaviour, schema, or prompts. Recommendations in the notes are not decisions; decisions belong in `AIDocs/12-Modernization/` or the module docs.

## 1. Place it

| Subject | Folder |
|---|---|
| One company | `AIDocs/product/competitors/<slug>/` |
| An industry direction, with several companies | `AIDocs/product/industry/<slug>/` |

`<slug>` is lowercase and hyphenated (`neru-health`, `omnichannel-intake`). Add a row to the table in `AIDocs/product/README.md`.

## 2. What every folder contains

- `README.md` — status, read-in-this-order table, one paragraph, one-line lesson, sources with dates, and the rules below.
- One file per topic a builder will look up (pipeline, channels, pricing, terms).
- `lessons-for-connect-answer-ai.md` — adopt, do better, avoid. Say what this repo already does when you have read it, and name the file. Do not turn the lesson into a design.

If there is no demo, proposal, or screenshot in the repo, say the notes are from public sources and do not invent screens. Harmony had a recorded demo; most studies will not.

## 3. How to research

- Read the vendor's own site, contract pages, and filings first, then trade press, then round-ups. A round-up is a lead, not a source, until the underlying page is opened.
- Date every source in the README table. "Read" means the day the page was opened.
- Mark numbers, accuracy, touchless rates, and ROI as **claims** unless the method is on the page (sample size, period, what was counted). When two of their pages disagree, quote both and do not pick a winner.
- When marketing shows an automatic action and the terms require a person to review it, record both. That gap is a finding.
- Summarise. Do not paste their pages, scripts, or UI copy. Record behaviour, never copy material.
- No PHI, tenant data, or secrets in the notes or in any search. A street address in their demo copy stays out.
- Statutes and CMS pages can be cited for what they say. Whether they bind a DME supplier is a legal question; say so and do not decide it.
- Check `AIDocs/product/competitors/harmony/` and `AIDocs/12-Modernization/expectations.md` so the lesson lines up with intake as this platform already describes it.

## 4. Rules to copy into the README

- **Internal only.** Do not publish the notes outside the company.
- **Record behaviour, never copy material.**
- **No PHI.**
- **Vendor claims are claims.**

## 5. Never

- Implement the product from the notes in the same run.
- Treat a vendor claim as a measured result.
- Store a demo recording, proposal, or screenshot that contains real patient data. If a recording is already in the repo, blur identifiers the way the Harmony notes describe, and say the notes are internal.
