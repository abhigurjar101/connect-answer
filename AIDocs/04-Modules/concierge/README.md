# concierge

## Purpose

The public website concierge: an AI guide that answers visitors from an approved knowledge file, moves the page to a section, takes a callback lead, and takes a request for a call. It is public. It has no principal and no tenant.

## Use cases

- `POST /api/v1/concierge/chat` streams the answer as server-sent events and runs up to five model turns with four tools: `show_section`, `save_lead`, `get_open_slots`, `book_call`.
- `POST /api/v1/concierge/lead` takes the contact form.
- Call times are generated, not stored: 30-minute weekday slots, 9:00 to 17:00 US Eastern, for the next two weeks, with two hours of notice. A booking is a request the team confirms by email.
- Per-caller limits live in the API process: 30 chats and 5 submissions per 10 minutes.

The prompt and knowledge are in `backend/src/connect/ai/prompts`. The tool metadata is in `backend/src/connect/ai/tools/concierge.py`. The model is reached through the `LanguageModel` port. Leads and call requests leave through the `EmailSender` port to `CONNECT_CONCIERGE_LEADS_TO`. When delivery is not configured the visitor is told to use the contact fallback.

## Tenant data

None. The module has no tables, no migrations, and no row-level security changes. It never asks for patient information. Lead contents are personal data: they are emailed to the team and are not logged.

## Events

None on the outbox. Logs carry `concierge.lead_delivered`, `concierge.call_request_delivered`, their `_failed` forms, `concierge.lead_discarded`, and `concierge.chat_failed`, each with a reference id or a reason and nothing a visitor typed.
