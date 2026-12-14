# Did the migration carry old bugs and old design into Python and React?

**Date:** 2026-12-13 · **Scope:** fax intake, patient, order, insurance (backend), and the patient and order screens (frontend) · **Question from the architect:** when C# was converted to Python and Angular to React, did the old system's bugs, tangled code and 12,000-to-21,000-line services come across, or was the design corrected?

## Short answer

Mostly corrected, with one large exception and a few habits coming back.

- **Old business-logic bugs are mostly fixed.** Every old defect documented in the old system's Brain Stroming audits and bug analyses was checked against the new code; "Fixed" needs a code citation.

  | Area | Old defects checked | Fixed or designed away | Partly | Carried over | Not built yet | Unclear |
  |---|---|---|---|---|---|---|
  | Fax intake | 53 | 40 | 8 | 2 | 0 | 3 |
  | Patient, order, insurance | 82 | 40 | 8 | 1 | 29 | 4 |

  The "not built" defects belong to features the new code does not have yet: the centralized insurance and patient sync jobs, and auto-purchase. They must be checked again when those features are built.
- **The 21,000-line order service problem is not repeated.** It is repeated in fax intake.
- **New defects were introduced:** 5 in intake and 9 in orders and billing. Two are serious for the demo: near-duplicate patients created automatically, and orders not checking branch access.
- **The old copy-paste habit is coming back.** The same rule is written in several places, and the copies already disagree.

## Size and shape, old against new

| Old | Lines | New | Shape |
|---|---|---|---|
| `OrderService.cs` | 21,456, one class | `modules/orders` | 90 files, 28k lines; largest class `OrderService` is 1,094 lines with 49 methods; 4 functions over 100 lines |
| `PatientService.cs` | 11,883, one class | `modules/contacts` | 29 files, 8k lines; largest class 483 lines; no file over 800 lines |
| `InsuranceService.cs` + `PatientInsuranceAuthService.cs` | 2,105 | `modules/coverage` | 55 files, 20.5k lines; `EligibilityChecks` is 1,618 lines with 57 methods (next to watch) |
| `FaxDataProcessing.cs` + FaxPhase activities | about 1,300 + activities | `modules/intake` | 171 files, 76k lines; **`Engine` is one class of 9,211 lines and 251 methods** (`application/engine.py`) |
| Angular `order-info-add-page.component.ts` | 3,315 (TypeScript only) | React `classic/modules/patients-orders` | Largest screen 719 lines; but other Classic pages run to 1,310 lines |

Other checks:
- **Order status:** no magic status ids. It is 4 states with an explicit move table and a single place where status changes (`orders/application/service.py:775`).
- **Money:** integer cents, never float.
- **Tenant checks:** every service re-checks the tenant.
- **Error handling:** `except Exception` appears 29 times in intake and 7 in orders, mostly around outside calls.
- **React:** screens use the generated API client and TanStack Query. There is 1 `any` in 81k lines of Classic code.

## What improved in the design

- **Orders, patients and coverage are split into modules with clear layers** (domain, application, api, infrastructure) and talk to each other through ports. The old services did everything in one file.
- **Side effects run only after a status move passes, in the same transaction:** insurance freeze, stock release and claim start. Bulk actions use one savepoint per order. Most old "half-saved" bugs cannot happen.
- **Fax intake has one stored state per case.** A failure retries, then becomes a person item, and nothing stays "AI Process Running". That removes the old stuck-fax, redo-loop and silent-failure families.
- **Matching, pricing and payer scoring are pure functions** in `domain/`, so they can be tested without a database.
- **Prompts are built in code.** The old drift between prompt files and running code is gone.

## What repeated or is coming back

1. **God class in intake.** `Engine` covers:
   - mail and sorting;
   - reading;
   - the directory;
   - patients and orders;
   - qualification, eligibility and authorization;
   - scheduling and messaging.

   This is the 21k-line `OrderService` problem in a new place.
2. **Hidden state.** Intake decisions travel as free-form strings in `case.marks`, used 149 times in `engine.py`, for example `"patient:create"` and `"doctor:<uuid>"`. About 19 optional collaborators are attached to the engine after it is built (`hosts/scheduler/intake.py:249-276`), so what an engine can do depends on wiring, not on its constructor.
3. **Copy-paste rules that already disagree.**
   - The rental rule exists in 4 places. `orders/domain/entry.py:204` accepts RENT, RENTAL, R and MS. `intake/domain/order_type.py:171` takes anything starting with RENT. `billing/domain/pricing.py:42` and `claims.py:571` take exactly RENT. So an "R" line is a rental at order entry but billed once as a purchase.
   - The HCPCS payment-category table is duplicated (`orders/domain/entry.py` vs `reference/domain/hcpcs.py`).
   - There are 3 different "primary policy" rules (`billing/domain/pricing.py:384`, `billing/application/claims.py:905`, `coverage/application/checks.py:379`).
4. **Paths that skip the rules.**
   - `OrderService.update` has no closed-order guard, and intake moves orders with `run_checks=False` (`intake/infrastructure/repository.py:1910`).
   - Status moves skip the edit lock that saves respect (`orders/application/service.py:630` vs `775`).
5. **Settings that do nothing.** `auto_purchase` is stored and never read. This is the same kind of defect as the old unused RR constant and REUSER flag.
6. **Dates stored as text:**
   - order date and needed date;
   - policy start and end, compared as strings;
   - call date and decision date.

## Old defects still present

| Old id | Defect | New code |
|---|---|---|
| BA-038 | An inactive patient can be matched to a new fax | `intake/domain/orders.py:245-252` has no active check |
| Fax Stage A | Mail from a sender not on the allowed list is dropped with no trace | `intake/application/collector.py:163-164` only counts it |
| SOTI F08 | A serial stays linked to a removed order line | `orders/application/service.py:699-707` |

**Partly fixed (16):**
- Claim failure is only a note when system notes are on.
- An order can be completed without delivery.
- Return and pickup do not end rental billing or return stock.
- Rental modifiers KH, KI and KJ are not sequenced.
- A doctor with an NPI read at low confidence is neither added nor asked.
- The subscriber relationship is not read.
- Duplicate orders are possible when one email carries several PDFs with different codes.
- An empty payer id leaves the charge open with no work item.

## New defects found in the Python code

| # | Defect | Evidence | Impact |
|---|---|---|---|
| N4 | **Near-duplicate patients are created automatically.** The fax match needs every name and the DOB to agree. Same last name and DOB with a different first name (a nickname or typo) returns "none". The engine then creates the patient through `contacts.record`, which skips the duplicate check that a manual add runs. | `intake/domain/orders.py:245-262`, `contacts/application/contacts.py:391-394` vs `228-233` | High: duplicate patients |
| O4 | **Orders do not enforce branch access.** Branch is a filter, not an access check, so read by id, copy and bulk actions work across branches. | `modules/orders` (no access check), `contacts/application/contacts.py:160-163` (search only) | High: security |
| O1 | **Billing ignores the policies chosen and frozen on the order** and reads the patient's policies directly. There are 3 different primary-policy rules. | `orders/application/insurance.py:161-164`, `billing/application/claims.py:899-907` | High: wrong payer billed |
| O3 | **The rental rule is copied in 4 places that disagree.** | See "What repeated" | High: wrong billing |
| N3 | **A fax is closed as junk without a person** when its unrecognised pages are ignored before the decision. | `intake/domain/inbox.py:154-160`, `engine.py:2511` | Medium: lost clinical pages |
| N1 | **An attachment over 25 MB is dropped silently** and re-downloaded every pass. | `intake/application/collector.py:272-274, 296-298` | Medium |
| N2 | **A commit in the middle of a unit breaks rollback.** The fax is left "new" and never sorted. | `collector.py:175, 282-292`, `engine.py:1953` | Medium |
| N5 | **A poison message retries forever.** There is no cap and no person item. | `collector.py:175-179` | Medium |
| O2 | **Insurance charges with no primary or workers' comp policy are skipped silently.** | `billing/application/claims.py:1017-1018` | Medium |
| O5 | **Dates are stored as text.** | `orders/infrastructure/models.py:45-46`, `coverage/infrastructure/models.py:105` | Medium |
| O6 | **Changing a line's quantity ignores stock holds.** | `orders/application/service.py:684-697` | Medium |
| O7 | **The rental billing job reads only the first 5,000 rentals.** | `billing/application/claims.py:744-746` | Medium (larger tenants) |
| O8 | **Status moves skip the edit lock.** | `orders/application/service.py:630` vs `775` | Low |
| O9 | **`auto_purchase` is stored and never read.** | `inventory/api/routes.py:372` | Low |

## What to do, in the improvement approach

**Before the demo,** inside the fax-intake, patient and order work already planned:

1. **N4:** run the duplicate check on every patient create, including `record`. Send near matches to a person.
2. **BA-038:** inactive patients go to a person instead of being matched.
3. **O4:** branch access on order and contact read by id, copy and bulk actions. This is plan task A4.
4. **O1 and O3:** one primary-policy rule and one rental rule, in one domain module each. Billing reads the order's frozen policies.
5. **Closed orders:** `OrderService.update` refuses closed orders; intake stops calling with `run_checks=False`.
6. **N1, N3 and N5:** an oversized attachment, a junk decision that ignored pages, and a message failing for the third time each become a person item.

**January, as the refactor of intake into stage services** (behind the same ports, no behaviour change, one stage at a time with tests first):
- **Split `Engine` into stages:** mail and sort; read; patient; doctor; order; qualification; eligibility; authorization; follow-up.
- **Replace the `case.marks` strings** with typed decisions.
- **Pass collaborators in the constructor**, not attached afterwards.
- **Fix N2** with one commit per unit.
- **Move dates to date types** (part of D-02's schema work).
- **Fix O6 to O9.**

**Guardrails so it does not come back:**
- **Size limits in CI:** no new file over 800 lines (D-10), and no class over 600 lines or function over 80 lines unless it is on an allowlist that may only shrink.
- **One home per rule:** a test fails if a rule's constants (rental codes, payment categories, primary policy) are defined outside their domain module.
- **One regression test per old defect,** named after the old id (`test_ba038_inactive_patient_not_matched`).
- **Every review of a converted module** checks the same four things: copies of rules, paths that skip checks, settings nobody reads, and dates or flags stored as text.

## How this review was done

- **Old defects:** taken from the old system's `AIDocs/Module/Fax`, `PatientManagement` and `Insurance` Brain Stroming audits, findings and bug analyses.
- **Checking:** two read-only reviewers checked each defect against the new code, and every "Fixed" cites code.
- **Spot checks:** I re-read the code for five claims myself: N4, the rental-rule copies, branch filters only, `run_checks=False`, and the engine marks count. All five hold.
- **Sizes:** measured with an AST scan of the Python modules and line counts of the React and Angular files.
- **Not covered:**
  - Angular UI defects from the old docs: 7 marked unclear.
  - Old defects that were never documented. Only audited pages and jobs are covered, so this is a floor, not a full count.
- **Nothing was run.** "Fixed" means the code prevents it, not that a test proves it. The regression tests above close that gap.
