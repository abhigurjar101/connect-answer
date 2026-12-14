# UI screen map for the December demo

Thread M2, 14 Dec 2026. Read-only inventory of `ui/apps/main-web/src/features/intake` (and `eligibility`, `copilot`) on the reference branch `origin/intake-employee-plan-and-next-steps` (commit `83282b9e`), and the demo path built from it on the M1 design system. Nothing from that branch is merged: screens are copied in by hand, one pull request each, onto `main`'s API.

Rules for every harvested screen (kickoff practices, decisions D-06, D-10):

- Placement and layout as the old system (D-06): the same menu entry, the same tabs in the same order, the same field order. The look is the M1 kit (`@connect/ui-web`), light and dark.
- New screens live under `/app`; Classic (`/classic/...`) stays frozen as the bridge.
- API types come from the Orval client and Orval MSW mocks only. The reference branch's hand-written `features/intake/api.ts` (3,296 lines, about 190 hand-written types) is not copied.
- Data in TanStack Query with the shared key builder; URL state for filters; skeletons while loading; no file over 800 lines; every component in Storybook in light and dark; axe-clean.

## 1. Inventory of the reference branch

Shared facts: no TanStack Query in intake (each screen loads with `useEffect` and `useState`); no raw `fetch` (all through `apiCall` in `lib/api.ts`); live views poll every 3 to 8 s (`useLive` in `parts.tsx`), there is no server push; saves are never optimistic and nothing handles 409; fax pages show as base64 PNG images, never as PDF; strings are hard-coded English; styling is `intake.css` (1,965 lines), not components.

Verdict: **keep** = copy with a restyle; **redo** = rebuild on the kit, keeping its logic and tests as the reference; **drop** = not in the demo path, left as it is on the reference branch.

### Board, queues and inbox

| Screen | Lines | What it does | API | Verdict |
|---|---|---|---|---|
| `IntakePage.tsx` | 181 | Shell for `/app/intake?tab=`: area groups and about 18 tabs | `GET /intake`, `POST /intake/hire` | Keep: add a Stage tab |
| `Board.tsx` | 772 | Kanban of orders by status column, card age, confidence, assignee, saved views | `GET /board` (5 s poll), assign, views | **Redo as the stage board**: best base |
| `WorkTabs.tsx` | 221 | Live view (KPIs, AI team, activity feed) and Needs you list | `GET /live` (3 s), `GET /needs` (6 s) | Keep: KPI strip and feed reused on the board |
| `WorkList.tsx` | 273 | Paged order table with tiles and filters | `GET /work` (5 s) | Keep, outside the demo |
| `Queues.tsx` | 571 | Queue helpers, take/give, order match review | `queuesApi.ts` | Keep, outside the demo |
| `InboxTab.tsx` | 593 | Fax inbox, filters, bulk actions, upload | `GET /faxes` (5 s), `POST /faxes` | Keep, outside the demo (upload is useful to load demo faxes) |
| `Resolve.tsx` | 578 | Inline fix-it form for one Needs you item | `POST /needs/{id}/resolve` | Keep: opens from a board card |

### Case and review

| Screen | Lines | What it does | API | Verdict |
|---|---|---|---|---|
| `CasePage.tsx` | 854 (over 800) | `/app/intake/cases/:caseId`: header, stage path, about 10 tabs; review tab puts the fax beside "What was read" and outlines a value's box when clicked | `GET /cases/{id}` (5 s), `/pages`, `/record` | **Redo**: carve the review tab out as the review workspace |
| `CaseReview.tsx` | 529 | `QualificationCard`, `PageTypes`, `PageViewer` (PNG with one box overlay) | requirements mark, page classify, page image | Keep the logic, redo the look on `PdfViewer` |
| `SplitReview.tsx` | 271 | Patients, documents and pages found on a fax | `/split` and moves | Keep, outside the demo |
| `FaxPages.tsx` | 459 | Page tools: rotate, split, merge, redact, crop, undo | page tools | Keep, outside the demo |
| `DocumentsTab.tsx` | 483 | Required documents checklist and files | `/documents` | Keep, outside the demo |
| `RecordForms.tsx` | 834 (over 800) | Patient and order forms on the case | `PUT /cases/{id}/patient`, `/order` | **Redo** for patient, order, policy |
| `MemberFields.tsx` | 65 | Member id and group number | `PUT /cases/{id}/member` | Keep: folds into the policy screen |
| `CaseExtras.tsx`, `DocumentActions.tsx`, `PatientIdentity.tsx`, `PatientStepsPanel.tsx` | 325, 101, 26, 232 | Notes, queue document actions, initials, patient-link results | various | Keep, outside the demo |
| `PatientSteps.tsx`, `PatientPage.tsx` | 1,097 (over 800), 178 | Patient-facing link wizard | `/public/intake/...` | Drop from the demo |

### Decisions, authorization, copilot, eligibility

| Screen | Lines | What it does | API | Verdict |
|---|---|---|---|---|
| `DecisionsPanel.tsx` | 184 | Match decisions with the AI's reason, choose, create, skip, undo | `GET/POST /cases/{id}/decisions` | **Redo as HITL cards** |
| `HandoverCard.tsx` | 74 | What was written into the order system | none (prop) | Keep as a feed item |
| `OrderChecks.tsx` | 460 | Required documents and prescription checks, with "Page N" evidence buttons | `checksApi.ts` | Keep: its page-evidence pattern is reused |
| `ReadyParts.tsx`, `WaitingSummary.tsx` | 233, 53 | Case header line, clean-order check, what is waiting | `readyApi.ts` | Keep: feed and header parts |
| `AuthorizationPanel.tsx` | 1,000 (over 800) | Prior authorization workspace | `/cases/{id}/authorizations` and actions | Defer to the last week, then redo split in parts |
| `MessagesPanel.tsx` | 263 | Doctor and patient messages | `/cases/{id}/messages` | Drop from the demo (move its `saveFile` helper to a shared lib) |
| `QualificationRules.tsx` | 714 | Admin rule sets per product | Orval rule-set calls | Drop from the demo (configuration) |
| `copilot/CopilotPage.tsx` | 180, no test | Chat over records; citations `[R1]` link to records | `/copilot/conversations`, `/ask` | **Redo for Ask the fax** |
| `eligibility/CheckPage.tsx` and 18 files | 913 (over 800) and more | Eligibility check result: deductible, out-of-pocket, co-insurance, authorization required, estimate | `eligibility/api.ts` (813) | **Redo**: extract the report card |

## 2. The demo path, screen by screen

Old placement (D-06) is where the person finds the thing today. The new screen takes the same place and layout under `/app`.

| # | Screen | Old placement | New route | Built from | M1 components |
|---|---|---|---|---|---|
| 1 | Stage board | New (intake is a new AI employee): menu AI employees > Intake | `/app/intake?tab=stage` | `Board.tsx` + `WorkTabs` KPI strip and feed | EnterpriseDataGrid is not used; columns of cards, `Tabs`, `Menu` (assignee), `Tooltip`, `Skeleton`, `EmptyState`, toasts, Motion for card moves |
| 2 | Review workspace | Classic Incoming Fax > fax (`/classic/dashboard/user/incomingFax/:faxId`), reference `CasePage` review tab | `/app/intake/cases/:caseId?tab=review` | `CasePage` review tab, `CaseReview.PageViewer`, `OrderChecks` evidence | `SplitPane`, `PdfViewer` (text layer, highlights, `activeId`), `Field`/`TextField`, `Button`, `ConfirmDialog`, toasts, `CommandPalette` |
| 3 | AI activity feed and HITL cards | Reference case header and Decisions tab | Side rail of the review workspace and of the stage board | `DecisionsPanel`, `HandoverCard`, `ReadyParts`, `WaitingSummary` | Cards, `Menu`, `Dialog` (edit), `ConfirmDialog` (reject), `Tooltip` (reason), toasts |
| 4 | Patient | Classic Patient Search > patient (`/classic/dashboard/user/patientManagement/:contactId`) | `/app/patients/:id` | Classic `PatientManagementPage` layout, reference `RecordForms.PatientForm` | `PageHeader`, `Tabs`, `Field`, `SelectField`, `ComboboxField`, `Checkbox`, inline edit with conflict state, toasts |
| 5 | Order | Classic orders (`/classic/dashboard/user/orders/:orderId`) | `/app/orders/:id` | Classic `OrderPage` tabs, reference `RecordForms.OrderForm` | as Patient, plus `Accordion` for the order tabs' sections |
| 6 | Policy with eligibility report | Classic order Insurance tab (`InsuranceTab.tsx`) | Insurance tab of `/app/orders/:id` | Classic `InsuranceTab`, reference `MemberFields`, eligibility `CheckPage` report part | `Field`, `SelectField`, report card, `Skeleton`, `Button` (check now), toasts |
| 7 | Audit timeline | Classic buckets `AuditDialog.tsx` | Drawer from patient, order and case | New, on Ghanshyam's history API (G2) | `Dialog` (drawer), list, avatars (person or AI), `EmptyState` |
| 8 | Ask the fax | Reference Copilot page | Panel in the review workspace | `CopilotPage` | `Dialog` or panel, form controls, citation links that set `PdfViewer` `activeId` |
| 9 | Dashboard | Classic Dashboard (`/classic/dashboard/user`, home buckets) | `/app` | Classic `HomePage`, `PatientDashboard` buckets | Cards by permission (from `/me/access`), `EnterpriseDataGrid`, `Skeleton`, charts (Recharts, not yet added) |

### What each demo screen needs that does not exist yet

| Screen | Gap | Owner | Needed by |
|---|---|---|---|
| Stage board | Columns are server statuses (incoming, needs you, qualification, docs missing), not the seven stages (receive, read, match, order, eligibility, qualify, ready). No per-stage timestamps on either branch, so no turnaround clock per stage. No push channel: only concierge chat streams today; the board polls every 5 s. | Kashyap (stage fields), Ghanshyam (event stream) | Contract freeze, Tue 12:00 |
| Review workspace | API evidence exists on `main`: `ReadValue.page`, `box`, `quote`, `confidence`, `confidence_reason` (`intake/domain/case.py:100`), and the original PDF at `GET /faxes/{fax_id}/file`. `box` is `[left, top, right, bottom]` page fractions; `PdfViewer` takes `{x, y, width, height}`: convert in the screen (`{x: l, y: t, width: r - l, height: b - t}`). Confidence is a category (high, medium, low, confirmed), so amber means low and medium. One rectangle per value, no polygons; person-typed values have no box. | Mahesh | Wed |
| HITL cards | No screen shows a confidence number, an approve, edit, reject trio, or handles concurrent edits. Decisions have choose, skip, undo only. | Kashyap (approve and reject on decisions, if missing) | Contract freeze |
| Patient, order, policy | Saves are last-write-wins: no version on `PatientRecord` or `OrderRecord`, no 409, no ETag. Inline edit with 409 handling needs a version field and a 409 response first. | Kashyap (K1 core schema carries the concurrency token) | Contract freeze |
| Eligibility report | A full screen exists on the reference branch only (`eligibility/CheckPage.tsx`, 913 lines). Needs the report shape from K3 and a card under 800 lines. | Kashyap (K3 report shape) | Tue |
| Audit timeline | No history API on `main` yet. | Ghanshyam (G2) | Contract freeze |
| Ask the fax | Copilot citations carry only `record_type`, `record_id`, `label` (`backend/src/connect/ai/copilot/domain.py:24`); they need `fax_id`, `page` and `box` to link into the PDF. | Product AI change (`ai-behaviour-change` skill) | Week two |
| Dashboard | Cards by permission need `GET /me/access` (G3); charts need Recharts (listed in the kickoff, not yet added). | Ghanshyam (G3), Mahesh (M3) | Tue noon shape |

## 3. Order of work after M2

1. M3: app shell in classic placement, Orval MSW mocks, menu and cards from `/me/access` (already planned for Tuesday).
2. Review workspace on mocks: it is the centre of the demo and its data already exists on `main`.
3. Stage board, then HITL cards in its side rail.
4. Patient, order, policy after the contract freeze, with the version and 409 path.
5. Eligibility report, audit timeline, dashboard; Ask the fax and prior authorization last.

## 4. Risks

1. **Real time.** Without per-stage timestamps and an event stream, the stage board shows cards jumping columns every few seconds instead of moving live. Raise both at the contract freeze.
2. **Conflicts.** The backend has no version or 409 on patient, order or member saves. The demo's "inline edit with 409 handling" cannot work until K1 lands.
3. **Size and drift.** `CasePage`, `RecordForms`, `AuthorizationPanel`, `PatientSteps` and `CheckPage` are over 800 lines, and the reference API layer is hand-typed. Harvest by carving one tab at a time into new files on the Orval client, keeping each screen's tests as the reference behaviour.

## 5. Wireframes

Low-detail wireframes of the two central screens are Storybook stories built only from the M1 kit and synthetic data: `Wireframes/Review workspace` and `Wireframes/Stage board` (`ui/packages/ui-web/src/wireframes/`). They show placement and the building blocks, not final behaviour.
