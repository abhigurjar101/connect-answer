# Sam, the Outbound Sales AI employee: source spec

This is the description of Sam as built in the older product (`MyOfficeAnswer`, .NET 8 with MySQL, and `AngularUI`, Angular 21). It was supplied on 2026-11-17 as the reference for rebuilding Sam in this repository. It describes the old system, not this one. What this repository has built so far is in `README.md` beside this file.

No secrets are in this file. Every key or password named below is a placeholder.

## 1. What Sam is

Sam is the "Outbound Sales" AI employee (employee key `outbound_sales`, team type `sales`). It works a company's prospect list by email and website chat, follows up on a schedule, stops the moment someone replies, qualifies the lead, and hands only hot leads to a person. Phone (consented) and Text (opted-in) exist in code but ship off until legal review and 10DLC.

The only other AI employee left in the old product is Jess (`customer_service`, team type `service`).

## 2. What a customer does with Sam (UI, in tab order)

Route: AI Employees, then Outbound Sales. Main tabs, then the "More" menu.

| Tab | What happens |
| --- | --- |
| Setup | Checklist of what's missing before Start (Brain, leads, email, sending account, mailing address). |
| Brain | Teach Sam about the business: About, Offer and pricing, Proof, Objections, FAQ, How it works, Audience, uploaded docs (.txt .md .csv .html .pdf), web pages. "Ask Sam" tests answers. Unanswered questions are collected. Sam never claims anything not in Brain. |
| Leads | Add leads one by one or import CSV. Duplicates and suppressed (unsubscribed) addresses are skipped. Lead groups. Mark do-not-contact, log a reply, log a call. |
| Email | One email template with merge fields (`{{firstName}}`, `{{company}}`, `{{senderName}}` and others), "Draft with AI", 500 words and 4,000 characters at most, per-lead preview, send test, saved email versions. |
| Results | Sends, opens, clicks, visits, replies per step; contact report and CSV; daily summary. |
| Replies | Incoming replies, auto-classified (interested, asked for a call or text, not now, not interested, wrong person, question, opt-out, out of office, auto-reply, complaint). Anything except out of office and auto-reply stops the lead's sequence. |
| Hot leads | Qualified leads handed off to staff (new, accepted, scheduled, then won, lost or returned). |
| Waiting for approval | Drafts pending review (manual mode). |
| Settings | Agent name, business, tone, time zone, from name and email, reply-to, mailing address, calendar link, signature, qualification bar, handoff email, channels, follow-up gap (3 days), max touches (5), daily cap (25), send window (08:00 to 17:00, Monday to Friday), summary time, test mode, AI disclosure, open and click tracking. Sending accounts: Gmail OAuth, Microsoft 365 OAuth, or SMTP. |
| Plays | Multi-step templates you can enroll leads into. Not production-ready, see section 8. |
| Website chat | Embeddable chat widget (public site key `tenant.xxxx`). Turns chats into leads, logs unanswered questions. |

Modes:

- Manual: Sam drafts, you approve or click Send (to one lead, a group, or everyone).
- Automatic: after the email is saved or approved and you click Start, Sam sends one lead at a time inside the window and daily cap.
- Test mode (default on): everything goes to a test address instead of real leads.

Nothing is drafted or sent until Start is clicked. Stop keeps settings, leads, and history.

## 3. What Sam does behind the scenes

1. Send loop (`OutboundSalesSendJob`, every 5 minutes): `RunAutomaticIfDue()` picks due leads and checks eligibility (not bounced, unsubscribed, or do-not-contact; under max touches; inside the window and day; under the daily cap; mailing address present; required merge fields present; not already sent). It merges the template and sends through the connected mailbox (Graph, Gmail or SMTP). It also adds a `List-Unsubscribe` and one-click header, an unsubscribe link, the mailing address, and a signed open pixel plus click links. Then `SendSummaryIfDue()` emails the daily summary.
2. Reply loop (`OutboundSalesReplyJob`, every 5 minutes): `PollReplies()` reads the inbox (Graph or Gmail), matches replies and bounces (NDRs) to sends by Message-ID, classifies them, stops the sequence, marks bounces, and raises hot leads.
3. Tracking (public): `GET /v1/OutboundSalesTrack/{tenant}/o/{token}` (open pixel), `/c/{token}?u=&s=` (click redirect, HMAC-signed so it can't be an open redirect).
4. Unsubscribe (public): `GET/POST /v1/OutboundSalesUnsubscribe/{tenant}/{token}` shows a confirm page and records the opt-out (suppression).
5. Website chat (public): `POST /v1/SamChat/message` with the site key; answers come from Brain.
6. Practice phone line (public): `POST /v1/SamPhone/{lineKey}`, a Vapi webhook that requires the `x-vapi-secret` header.
7. Weekly report (`SamWeeklyReportJob`): builds a report (lead sources, chat to lead and booked, unanswered questions) and saves it to `AI_SALES_WEEKLY_REPORT`.
8. Shared AI-team plumbing: every action records a duty run, a usage ledger entry, and a contact ledger entry (cross-employee contact limits), and raises work items ("Needs you").
9. AI calls go to Azure OpenAI (`OpenAI:*`, `OutboundSales:AiDeployment`, `AiFastDeployment`, `AiReasoning`). These cover drafting, brain split, coverage and ask, reply classification, and style learning.

## 4. Code map of the old system

Backend (`MyOfficeAnswer`, .NET 8, EF Core and MySQL, no EF migrations):

- Controllers (`API\Controllers`): `OutboundSalesController` (authorized, `/v1/AiEmployees/outbound_sales/*`, about 95 endpoints: hire, stop, start, pause, settings, playbook, steps, brain, leads, accounts, groups, drafts, handoffs, reports, style, profile, plays, website, channels, eval), `OutboundSalesTrackController`, `OutboundSalesUnsubscribeController`, `SamChatController`, `SamPhoneController` (all anonymous).
- Service: `Core.Service\Implementation\OutboundSalesService*.cs` (main, Analytics, Phase4, Phone, Style, Workspace).
- Infrastructure: `Core.Service\OutboundSales\` (mail senders, inbox clients, OAuth client, MIME builder, DNS lookup, Vapi client, data protection).
- Rules and pure logic: `Domain\OutboundSales\*`, `Domain\Helpers\OutboundSalesRules.cs`.
- Entities: `Domain\Entities\AiSales*.cs` (plus shared `AI_*` team tables). DbSets: `Data\ApplicationDbContext.AiSales.cs`.
- DI: `Core.Service\ConfigureService.cs` (`AddCoreServices`), shared by API and WorkerService.
- Jobs: `WorkerService\Quartz.Scheduler\Jobs\OutboundSales*Job.cs`, `Sam*Job.cs`, registered in `ConfigureJobs.cs`.
- Hosted service in API: `API\HostedServices\AiEmployeeCallSweepService.cs`.
- Tests: `Test.OutboundSales` (530 tests).

Frontend (`AngularUI`, Angular 21 standalone and signals):

- `src\app\main\ai-employees\pages\outbound-sales\` (page and `tabs\sales-*.component`).
- Constants and models: `constants\outbound-sales.constants.ts`, `models\outbound-sales*.models.ts`.
- API service: `services\` (`/v1/AiEmployees/outbound_sales/...`); contract list in `constants\ai-employee-backend-contract.ts`.
- Tests: `node tools/test-ai-employees.cjs` (311 specs).

## 5. Database of the old system

Tables (all created by scripts, `CREATE TABLE IF NOT EXISTS`, idempotent, each with a `.rollback.sql`):

- Sam: `AI_SALES_*` (LEAD, LEAD_GROUP, LEAD_GROUP_MEMBER, IMPORT, STEP, DRAFT, SEND, REPLY, EMAIL_EVENT, HANDOFF, ACTIVITY, CONSENT, DOMAIN, OAUTH_STATE, SENDING_ACCOUNT, PLAYBOOK, PLAY, PLAY_STEP, PLAY_ENROLLMENT, CHAT_SITE, CHAT_SESSION, CHAT_MESSAGE, CHAT_UNANSWERED, REPORT, WEEKLY_REPORT, WRITE_USAGE), `AI_EMPLOYEE_BRAIN*`.
- Shared AI team: `AI_EMPLOYEE`, `AI_EMPLOYEE_HIRE`, `AI_EMPLOYEE_DUTY`, `AI_DUTY_CATALOG`, `AI_DUTY_RUN`, `AI_WORK_ITEM`, `AI_USAGE_LEDGER`, `AI_CONTACT_LEDGER`, `AI_PLAN`, `AI_WORKFLOW*`, `AI_STAFF_LESSON`, `AI_SUPPORT_REQUEST`, call tables.

The old system has one database per tenant (`app_{tenant}db`) plus a catalog database (`app_defaultdb`). This repository uses one PostgreSQL database with row-level security instead, so the apply order of the old scripts does not carry over.

## 6. Configuration of the old system

| Key | Purpose |
| --- | --- |
| `AiEmployees:MailStub`, `MailStubSinkPath` | Write mail to a file instead of sending (development only). |
| `AiEmployees:VoiceStub`, `VapiStubSinkPath`, `VoiceStubPath` | Fake voice calls. |
| `AiEmployees:SamPhone:Live`, `SamPhone:Inbound` | Practice phone line through Vapi. |
| `AiEmployees:Vapi:ApiKey`, `Vapi:PhoneNumberId`, `Vapi:BaseUrl` | Vapi. |
| `AiEmployees:SamPhoneEnabled`, `SamTextEnabled`, `SamTenDlcComplete`, `SamColdCallsPurchasedLists` | Call and text channels, off until legal review and 10DLC. |
| `AiEmployees:WebsiteScrapeStub` | Fake website scrape. |
| `AiEmployees:WeeklyReportEmailEnabled` | Weekly report email. Keep off, see section 8. |
| `AiEmployees:RecordingPurge*`, `RecordingUrl*` | Call recording retention. |
| `OpenAI:Endpoint`, `OpenAI:Key`, `OpenAI:Deployment` | Azure OpenAI. |
| `OutboundSales:AiDeployment`, `AiFastDeployment`, `AiReasoning` | Model deployments. |
| `OutboundSales:AppUrl`, `PublicApiUrl` | Links in emails (unsubscribe, tracking, OAuth return). |
| `OutboundSales:Google:ClientId`, `ClientSecret`, `RedirectUri`, `AppVerified` | Gmail OAuth. Needs a verified Google app in production. |
| `OutboundSales:Microsoft:ClientId`, `ClientSecret`, `RedirectUri`, `AppDisplayName` | Microsoft 365 OAuth. |
| `OutboundSales:DataProtection:BlobUri`, `KeyVaultKeyId` | Encrypts mailbox tokens and the tracking key. Shared by API and Worker. |

## 7. Known gaps in the old system

1. Plays don't send. `RunDuePlayStepsNow` marks a step as sent and records a contact, but never sends an email, call, or text, and never advances past step 1. `SamPlayStepJob` is deliberately not registered.
2. Weekly report email: with `WeeklyReportEmailEnabled=true`, the report is marked emailed but nothing is sent.
3. Several `AiEmployees.*.sql` scripts are labeled "LOCAL DEV ONLY".
4. No production appsettings: DataProtection must use the shared Key Vault key so the API and Worker can both decrypt mailbox tokens.
5. Gmail OAuth needs Google app verification for the restricted Gmail scopes. Microsoft needs a production app registration or admin consent.
6. Old hardcoded stage database passwords in `Processor\DurableWorkflow.Server\Startup.cs` and `Domain\TestEntities\AppFcdbContext.cs` (not Sam code) need rotating and removing.

A fix made in the old system on 2026-11-17: tenant codes are validated before being placed into the database connection string, which blocks connection-string injection through the public tracking and unsubscribe URLs.
