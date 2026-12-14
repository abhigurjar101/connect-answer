# outreach

## Purpose

Sam, the Outbound Sales AI employee. A tenant hires Sam, gives it a list of leads and one email, and Sam works the list.

The older product's version of Sam is described in `sam-source-spec.md`. This module rebuilds it in slices. Only the first slice exists.

## What is built (slice 1)

| Area | What works |
| --- | --- |
| Hire | Sam is hired and paid for on the AI employees page (`/app/employees`, see the `plans` module). The first administrator to open Sam after that sets it up: manual mode, test mode on. |
| Settings | Business name, mailing address, from name, reply-to, test mode and test address, emails per day (25), emails per lead (5), days between follow-ups (3), sending hours (08:00 to 17:00), time zone. |
| Leads | Add one lead, import a CSV file, search, and mark a lead do not contact or allow it again. |
| Email | One email with merge fields (`{{firstName}}`, `{{lastName}}`, `{{company}}`, `{{senderName}}`, `{{businessName}}`), at most 500 words and 4,000 characters, with a preview for a lead. |
| Checklist | Business details, leads, email, mailbox. Each item is worked out from the data. |

**Sending is built: first email, follow-ups, and sending by itself.** An organization connects its own mailbox: Microsoft 365 or Outlook by signing in with Microsoft, or Google (for example a Wix address on Google Workspace) with its own Google OAuth client id and secret. It then sends a test email, and sends to leads by hand from the Send tab, or lets Sam send by itself with Start and Pause. Sam also reads replies and bounces (see Replies below), so anyone who answers stops getting emails.

### Mailbox and sending

- The customer creates an OAuth client in their own Google Cloud project, as an Internal app, with the `gmail.send` and `gmail.readonly` scopes. No Google review is needed. A mailbox connected before reading existed has `can_read` false: sending works, replies are not seen, and the Mailbox and Replies tabs ask the person to sign in again.
- Client secret and refresh token are encrypted with `CONNECT_SECRET_KEY` (Fernet; comma-separated keys allow rotation). The sign-in `state` is signed, expires in 15 minutes and works once.
- The redirect address is `{CONNECT_API_PUBLIC_URL}/api/v1/outreach/google/callback`. The person returns to `{CONNECT_WEB_BASE_URL}/app/sam`.
- Test mode (on by default) sends up to 3 sample emails to the test address with `[TEST] ` in the subject, no unsubscribe link, and no effect on the daily cap. Real sending needs business name and mailing address, and an administrator.
- At most once: a `sending` row is committed before Google is called, and a partial unique index (`sales_sends_once`: tenant, lead, touch, real and not failed) refuses a second send. If Google rejects the mailbox, Sam stops and marks it `needs_reconnect`.
- Every real email has the mailing address, an unsubscribe link, and `List-Unsubscribe` with one-click POST. The public page shows on GET and only unsubscribes on POST.
- The daily cap counts from local midnight in the organization's time zone.
- Follow-ups (`sales_follow_ups`, steps 2 to 10, in order) go out the gap in days after the step before, up to emails per lead. A removed step removes the ones after it. Follow-ups are not sent in test mode.
- Start sets `running` and mode `automatic`. It needs test mode off and nothing blocking. The scheduler (`send-outreach`, every 5 minutes) gives each running Sam one pass: weekdays only, inside the sending hours, under the daily cap, at most 10 emails a pass, follow-ups first. Manual mode or test mode clears `running`.
- A lead with a blank the email needs is saved as `skipped` for that step, so it is not picked again every pass.

### Microsoft 365 and Outlook mailboxes

- One multi-tenant Entra app, registered by us, that customers approve (`CONNECT_OUTREACH_MICROSOFT_CLIENT_ID` and `_SECRET`, on the API and the scheduler). Without them the Mailbox tab says Microsoft is not switched on; Google still works. Register the Web redirect URI `{CONNECT_API_PUBLIC_URL}/api/v1/outreach/microsoft/callback` (one per environment), "Accounts in any organizational directory and personal Microsoft accounts", implicit flow off. Publisher verification is strongly recommended: without it many organizations block user consent.
- Delegated permissions only: `openid profile email offline_access User.Read`, plus `Mail.Send` (or `Mail.Send.Shared`), plus `Mail.Read` (or `Mail.Read.Shared`) only when "Let Sam read replies" is ticked. Never `Mail.ReadWrite`.
- Sign-in is the authorization-code flow with PKCE (S256) at `/common`. The verifier is derived from the link's one-time value with `CONNECT_SECRET_KEY`, so it is never stored. The `state` is signed for Microsoft only, lasts 15 minutes and works once. Signing in again keeps the old connection working until the new one finishes.
- Mailbox types: `own` (the person who signs in) or `shared` (for example sam@company.com; the person needs Send As). For a shared mailbox Sam sends one short check email from it to the person at connect time; if Exchange answers `ErrorSendAsDenied` the mailbox waits in `needs_it_setup` and the Mailbox tab offers Check again. Personal Outlook.com, Hotmail, Live and MSN accounts are flagged and Sam sends at most 100 emails a day from them; they cannot use a shared mailbox.
- Organizations that let only IT approve apps: Microsoft returns `AADSTS65001`/`90094`, the person lands on the Mailbox tab with a ready-made IT email and the admin-consent link (signed `state`, good for 30 days). When IT approves, the person is told to sign in again.
- Sending posts base64 MIME to Graph `sendMail` (`/me` or `/users/{shared}`), so mail lands in the customer's Sent Items. Sam sets its own `Message-ID` and keeps it as `thread_id`; replies are matched by `References`/`In-Reply-To`, or, for mail Outlook saves without headers, by the oldest message in the same `conversationId`. Only the sender, subject and Graph's `bodyPreview` are kept, as with Google.
- Microsoft hands out a new refresh token on each refresh. It is encrypted and saved at once, and the next call in the same run uses it. Access tokens stay in memory for 50 minutes. `invalid_grant` marks the mailbox `needs_reconnect`; `invalid_client` is treated as our own fault, not the customer's.
- Disconnect forgets the row; the customer can also remove the app at myapps.microsoft.com. Only one provider at a time: switching needs Disconnect first.

### Replies and Hot leads

- Every 5 minutes the scheduler (`read-replies`) looks at the new inbox messages of each connected mailbox that may be read. A message counts only if its Gmail conversation (`sales_sends.thread_id`) is one Sam started, it is not from the mailbox itself, and it arrived after the email. Only the sender, subject and Google's short preview (at most 200 characters) are kept, in `sales_replies`. Never the full message. One row per message (`sales_replies_message_once`), so checking twice counts once.
- Meaning is worked out with plain rules (`domain/replies.py`), not AI: bounce, out of office, automatic reply, asked to stop, complaint, not interested, wrong person, not now, asked for a call, interested, question, other. Order matters: "not interested" beats "interested". Brain's AI will replace these rules later.
- Effect on the lead: out of office and automatic replies change nothing. A bounce sets `bounced`. Asked to stop and complaint set `unsubscribed`. Anything else sets `replied`. All of those stop follow-ups. A permanent stop is never softened and `do_not_contact` is never overridden.
- Interested and asked for a call also add a Hot lead (`sales_handoffs`), one open at a time per lead. Hot leads can be accepted, given a meeting time, marked won or lost, or sent back to Sam, which makes the lead `active` again so follow-ups carry on.
- A reply that did not come through the mailbox, such as a phone call, can be logged by hand (`POST /leads/{id}/reply`).
- If Google refuses reading, `can_read` is switched off and sending is not affected. If the connection itself is refused, the mailbox is marked `needs_reconnect`.

### Tracking, Results and the summary email

- With "Track opens and clicks" on (the default) a real email also carries an HTML copy: the message text with its links wrapped, the footer, and a one-pixel image. Test emails and the summary are plain text. The plain-text copy is unchanged. The unsubscribe link is never wrapped.
- Links are signed (`application/tracking.py`). An open link names one sent email. A click link also signs the address it goes on to, so it cannot be turned into a redirect to another site; only plain `http` and `https` addresses are followed. A made-up open link still gets the image and records nothing.
- A visit is stored in `sales_events` with no address and no device details, only `likely_scanner`: true when the visit comes within 3 seconds of sending, has no browser name, or names a known mail scanner or bot. Results leave those out unless "Include likely scanners" is on. Opens are approximate by nature.
- Results tab: today's counts (sent, opened, clicked, replies, new hot leads, failed), a per-lead table (emails sent, opens, clicks, reply, meeting or won) with search, date range, and the two include switches, and a spreadsheet download. Spreadsheet cells that start with `=`, `+`, `-` or `@` are quoted so imported names cannot run as formulas.
- Summary email: off, daily or Mondays, sent after 17:00 local time from the connected mailbox to itself, once a day (`summary_sent_on`). The `send-summaries` job runs every 30 minutes. "Email me a summary" sends one now.

### Brain, style and AI drafting

- The Brain (`sales_brain_facts`, `sales_brain_sources`) holds short facts Sam may say, each with a kind (about, offer, proof, objection, faq, how, audience, other). Budget 14,000 characters in all, at most 600 per fact. Five or more facts is "enough" for drafting. Facts are typed in, taught from pasted text, a document's text (the browser reads `.txt`, `.md`, `.csv`, `.html`; PDF is not supported yet), or a public web page. Forgetting a source forgets its facts.
- A model sorts the text into facts when `CONNECT_ANTHROPIC_API_KEY` is set (`CONNECT_OUTREACH_MODEL`, default `claude-sonnet-5-5`). Without a key the Brain still works by hand and text is split by paragraph; asking, drafting and style lessons say AI is not switched on.
- Website, document and sample text is untrusted. Prompts tell the model to treat it as data, the model is given no tools, and its answer is checked before anything is shown or saved: facts are cut to length and checked for kind; a draft goes through the same rules as an email typed by hand and is refused, not repaired, if it uses a blank that does not exist.
- The web page reader (`integrations/web/pages.py`) goes only to the public internet: `http` and `https` on ports 80 and 443, no user name in the address, every resolved address must be public (not loopback, private, link-local, carrier-grade NAT or reserved), every redirect is checked the same way, at most 1 MB and 4 redirects, and only text pages. Known gap: the name is checked and then fetched, so a name that changes its answer between the two could point inside. Run the API with no route to private networks for a stricter setup.
- Talk to Sam answers only from the facts, or says "I don't know yet." The person can teach the right answer, which is saved as an FAQ fact.
- Writing style is a list of rules (one per line, at most 1,500 characters). Sam can work them out from pasted sample emails; the person edits them. Drafts follow them.
- Draft with AI writes a first email from the facts and the style rules. It is never saved: the person reads it, edits it and saves it as their own.
- Limits per organization per month, counted atomically in `sales_ai_usage`: 10 drafts, 300 questions, 40 sorting runs, 10 style lessons. A refused or unusable answer still counts.

### Round two: emails and groups, any lead file, hot-lead alerts, the whole website, weekly reports

Migration `20261117_0019` adds everything below.

**Several emails and groups.** Up to 10 emails (`sales_templates`); one is the default. The email saved before this round became "Main email", the default (`sales_email_templates` is kept, unused, for a safe downgrade). Groups (`sales_groups`, `sales_group_members`) can each have an email. A lead's first email is, in order: the one chosen for that lead, its oldest group's with an email, the default. A deleted email falls back to the default. The Send tab can send first emails to one group, and can send one chosen email to all of them; follow-ups are the same for every email.

**Blanks with a fallback.** `{{firstName|there}}` uses "there" when a lead has no first name, so the lead is not left out. Blanks: firstName, lastName, company, title, city, industry, senderName, businessName, bookingLink. Signature and booking link are settings; with "add the booking line" on, emails that do not use `{{bookingLink}}` get "Pick a time that suits you: <link>".

**Leads from any file.** `infrastructure/files.py` reads .xlsx/.xlsm, .xls, .csv/.tsv/.txt (any delimiter, with or without a header row), .vcf, .json, .docx (tables, else the text), .pdf (text, 50 pages), and web pages; anything else with text is searched for addresses. Limits: 5 MB, 5,000 rows, 60 columns; spreadsheets are checked for zip bombs. The browser sends the file as base64; the person checks the column matching, then imports, optionally into a new or existing group. Missing details: a first name is filled in only from an address like pat.lee@ or pat_lee@; a company and website only from a business domain (never gmail.com and the like); team inboxes (info@, sales@...) never get a name. Guessed details are marked and shown as "Guessed". Leads missing a first name or company, or with a guess, are listed under "Need details". Leads can be edited (not the address) and given their own email.

**Hot leads.** The organization chooses what counts (`hot_on`): replies with interest, asks for a call, asks a question, clicks the booking link, or any reply from a person. Never hot: opt-out, complaint, bounce, out of office, automatic, not interested, wrong person. A hot lead stops Sam, and Connect Answer emails `notify_emails` at once through the outbox (the platform's own sender, so it works even if the mailbox connection breaks). The scheduler reads the mailbox's sent folder too: a reply someone on the team sends by hand in Sam's conversation is stored as kind `team`, stops Sam with that lead, and marks the hot lead answered (`team_replied_at`, status accepted). A hot lead nobody answers within 24 hours gets one reminder. Accepting, scheduling or winning by hand also counts as answered. Sam never answers a hot lead by itself. Text alerts are not built.

**The whole website.** "Read my website" queues a read (`sales_brain_crawls`); the API runs it right after answering, and the `run-crawls` job picks up any that did not start and re-reads every site after 30 days. A read follows robots.txt, starts from the sitemap and the home page, stays on the same site, reads at most 60 pages with about/team/contact/pricing/services first, and skips pages whose text has not changed since last time (`sales_brain_pages`). A model writes a business profile (`sales_business_profiles`: summary, services, audience, owner, team, contact, pricing, locations, proof) and facts; contact details found on the pages fill gaps; each later read keeps what it did not find again. "Not on your website" lists what is missing. Facts are never stored twice (unique index on lower-case text). The Brain now holds up to 200,000 characters; a prompt gets the most relevant facts within 14,000 (pinned first, then those sharing words with the question or goal). Limit: 8 reads with AI per month. New fact kinds: team, contact.

**Weekly reports.** Every Monday from 8 a.m. local time (`weekly-reports` job), last week's report (Monday to Sunday) is kept in `sales_reports` and emailed from Connect Answer to `report_emails` when `weekly_report` is on. It holds the numbers, results per email, replies by kind, hot leads, a summary and suggestions (written by the model when one is configured, from the numbers only). The Reports tab shows past weeks and the week so far.

### Safeguards found by testing every route

- **Background jobs check payment.** Sending, reading replies, the summary email, weekly reports and website reads skip an organization that is not paying for Sam (`composition/billing/payments.has_employee`), so a lapsed subscription stops them at once.
- **Brain facts are never stored twice** (lower-case text is unique per organization). Adding or editing a fact into a copy of another says so (409). Teaching text that adds nothing new says so and creates no empty source.
- **A failed AI call is not charged.** The monthly use is given back when the model errors; a refused or unusable answer still counts.
- **Forgetting a website** also forgets which pages were read, so reading it again learns everything again. Facts a person deleted from an earlier read stay deleted unless a page changed.
- **Website reads report that they are alive** (`heartbeat_at`). A read silent for 15 minutes no longer blocks a new one and is marked failed by the scheduler. A site that gave under 600 characters of text gets a note saying it may need JavaScript.
- **The queued read is saved before the background job starts** (`ClientSales.commit`); otherwise the job could not find it.
- **Weekly reports** are kept for every organization with Sam, made up on any later day if Monday was missed, not written for weeks before Sam was hired, and not emailed for a week with nothing in it. Hot-lead reminders go out even when replies cannot be read.
- Importing known leads into a group matches the exact address.

### Which AI Sam uses

One function (`composition/ai/wiring.py`, used by the API and the scheduler) picks the model: **Azure OpenAI** when `CONNECT_AZURE_OPENAI_ENDPOINT` (https only, like `https://<resource>.openai.azure.com`), `CONNECT_AZURE_OPENAI_API_KEY` and `CONNECT_AZURE_OPENAI_DEPLOYMENT` are all set; otherwise **Anthropic** when `CONNECT_ANTHROPIC_API_KEY` is set; otherwise none, and Sam's Brain works by hand and says AI is off. `CONNECT_AZURE_OPENAI_API_VERSION` defaults to `2024-10-21`. The Azure adapter (`integrations/llm/azure`) calls the deployment's Chat Completions endpoint in one piece with no tools, never logs the key, the prompt or the answer, and refuses a deployment name that is not letters, digits, dots, dashes or underscores. The public website concierge uses tools and stays on Anthropic. Check the connection with `uv run python scripts/setup/check_ai.py`. On Render the settings are set by hand (`render.yaml` lists them); `CONNECT_SECRET_KEY` must be identical on the API and the scheduler.

### Running it locally

API, web preview and scheduler run as hidden background processes (logs in `%LOCALAPPDATA%\connect-dev`). The scheduler is `python -c "from connect.hosts.scheduler.main import main; main()"` from the repo root; it has no AI key locally, so AI features say so.

## Who does what

| Person | Can |
| --- | --- |
| A tenant's owner or admin | Hire Sam, change settings, and everything a member can. |
| A tenant's member | See Sam, add and import leads, mark do not contact, write the email. |
| Staff | Nothing through these routes. They are for the client workspace. |

Organization type is not checked. A business outside healthcare hires Sam the same way a medical one does. Staff approval is not needed either: an organization can hire once its own setup steps are done.

Sam must be paid for. Every route except reading Sam's state refuses with "hire Sam on the AI employees page first" until the organization has an AI employee subscription for `outbound_sales` that gives access. Billing owns that answer; the API host passes it in (`OutreachRuntime.has_employee`). The `outreach` entry in the staff module switch is not consulted.

## Rules worth knowing

- A lead's address is stored in lowercase and is unique per tenant.
- Only `active` leads may be contacted. `do_not_contact`, `unsubscribed` and `bounced` are stops. Adding or importing a stopped address never brings it back.
- A person can switch `do_not_contact` on and off. `unsubscribed` and `bounced` cannot be undone by hand.
- An import reports what it added, what was already in the list, what was skipped as stopped, what appeared twice in the file, and which lines it could not read, with line numbers. A file holds at most 2,000 leads.
- An email that uses an unknown merge field is refused when saved. The preview lists fields the lead has no value for; sending must refuse those when it is built.
- Leads are business contacts. The import screen tells people not to include patient information.

## Routes

All under `/api/v1/tenants/{tenant_id}/sales-agent`, for a signed-in member of that tenant.

| Route | Does |
| --- | --- |
| `GET ""` | Sam's state: hired or not, settings, checklist, lead counts. |
| `POST /hire` | Hire Sam. |
| `PUT /settings` | Save settings. |
| `GET /leads`, `POST /leads` | List and search; add one. |
| `POST /leads/import` | Add leads from CSV text. |
| `PUT /leads/{id}/do-not-contact` | Stop or allow one lead. |
| `GET /email`, `PUT /email` | Read and save the email. |
| `GET /email/preview` | The email as one lead would get it. |
| `GET /mailbox`, `PUT /mailbox/app`, `POST /mailbox/connect`, `DELETE /mailbox` | Mailbox status, save client id and secret, start Google sign-in, disconnect. |
| `POST /mailbox/microsoft/connect` | Start Microsoft sign-in: own or shared mailbox, with or without reading replies. |
| `GET /mailbox/microsoft/admin-consent` | The approval link for IT and an email asking them to use it. |
| `POST /mailbox/microsoft/check` | Try a shared mailbox's Send As again. |
| `GET /send`, `POST /send/test`, `POST /send` | Send overview, test email, send what is due now. |
| `POST /send/start`, `POST /send/pause` | Let Sam send by itself, or stop. |
| `GET /follow-ups`, `PUT /follow-ups/{touch}`, `DELETE /follow-ups/{touch}` | The emails after the first. |
| `GET /replies`, `POST /replies/check`, `POST /leads/{id}/reply` | Replies (filter by `kind`), look at the mailbox now, log a reply by hand. |
| `GET /handoffs`, `PUT /handoffs/{id}` | Hot leads; actions `accept`, `schedule`, `won`, `lost`, `return`. |
| `GET /brain`, `POST /brain/facts`, `PUT` and `DELETE /brain/facts/{id}`, `POST /brain/learn`, `DELETE /brain/sources/{id}`, `POST /brain/ask` | The Brain. |
| `GET /style`, `PUT /style`, `POST /style/learn`, `POST /email/draft` | Writing style, and the AI draft. |
| `GET /templates`, `POST /templates`, `PUT` and `DELETE /templates/{id}`, `POST /templates/{id}/default` | Up to 10 emails. |
| `GET /groups`, `POST /groups`, `PUT` and `DELETE /groups/{id}`, `POST /groups/{id}/members`, `POST /groups/{id}/members/remove` | Groups. |
| `PUT /leads/{id}`, `POST /leads/files/preview`, `POST /leads/files/import` | Edit a lead; read and import a file. `GET /leads` takes `group_id` and `needs`. |
| `POST /brain/crawl`, `GET /brain/profile` | Read the whole website; the business profile and recent reads. |
| `GET /reports`, `GET /reports/this-week`, `GET /reports/{id}` | Weekly reports. `POST /send` takes `group_id`, `lead_ids`, `template_id`; `POST /send/test` takes `template_id`. |
| `GET /report/today`, `GET /report/contacts`, `GET /report.csv`, `POST /report/summary` | Results, the download, and a summary now. |

Public, no sign-in, under `/api/v1/outreach`: `GET /google/callback` (signed state), `GET` and `POST /unsubscribe/{token}`, `GET /t/o/{token}` (open image), `GET /t/c/{token}?u=` (click, then redirect).

## Data

Migration `20261117_0012` adds `sales_agents` (one row per tenant), `sales_leads`, and `sales_email_templates` (one row per tenant). Migration `20261117_0014` adds `sales_mailboxes` (one per tenant) and `sales_sends`. Migration `20261117_0015` adds `sales_follow_ups`, the `running` switch, and the `skipped` send status. Migration `20261117_0018` adds `sales_brain_sources`, `sales_brain_facts`, `sales_style` and `sales_ai_usage`. Migration `20261117_0017` adds `sales_events` and the `track_opens`, `summary` and `summary_sent_on` columns. Migration `20261117_0016` adds `sales_replies`, `sales_handoffs`, the `replied` lead status, `sales_sends.thread_id`, and `can_read` and `replies_checked_at` on the mailbox.

Row-level security: a tenant's people read and write only their own rows, and only while that tenant is the one they are working in. Staff can read and write them. Nothing is visible without a signed-in principal.

## Boundaries

`outreach` imports no other module. The API host gives it a member-role lookup (`OutreachRuntime`). The README in `backend/src/connect/modules` plans a separate `employees` module for hired AI employees; until a second employee exists, Sam's hire state lives here.

## Screens

`/app/sam` in the client workspace: Get ready, Brain, Leads, Email, Mailbox, Send, Replies, Hot leads, Reports and Settings. Alert emails link to `/app/sam?tab=hot`, reports to `?tab=results`. Until Sam is paid for it shows a pointer to the AI employees page.

## Not built yet

In rough order:

1. Choosing the sending days (weekdays are fixed).
2. Text-message alerts for hot leads.
3. AI classification of replies and suggested answers, and PDF documents for the Brain.
4. Visits to your own website counted as "visited site".
5. SMTP mailboxes, and Microsoft alias addresses (Sam sends from the person's own address or a shared mailbox).
6. Brain, "Draft with AI", website chat, lead groups, saved email versions, plays, phone and text.
