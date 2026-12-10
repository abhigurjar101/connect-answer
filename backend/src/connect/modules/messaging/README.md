# messaging

The overview of what messaging keeps is in `modules/README.md`. This file notes the parts
added by the parity build and what needs an outside account.

## Documents sent by text

A document link sent by text now uses `portal`'s shared secure-link service (purpose
`messaging.document`): only the token's hash is kept, the link works until its end (1 to
14 days) for many openings, and withdrawing the document link withdraws the shared link.
It opens at `/api/v1/messaging/document/{tenant}/{token}`. Links sent before this change
keep working until they end.

## Phone number check (Twilio Lookup)

`integrations/messaging/twilio_lookup.py` asks Twilio Lookup v2 (line type intelligence)
whether a number is a mobile, a landline or VoIP, and its carrier. It is used only when
`CONNECT_TWILIO_LOOKUP` is on and Twilio is configured; otherwise the local fake answers.
**Needs the owner's account**: Twilio Lookup is a paid add-on on the Twilio account.

## Mailboxes (staff mail)

Operations › Mail (`/app/mail`) reads and sends mail from the organization's Microsoft 365
mailboxes, through the same Graph app client the fax mailbox uses
(`integrations/email/graph_mailbox.py` `GraphAppClient`, with
`graph_staff_mailbox.py` `GraphAppStaffMailbox` behind the `StaffMailbox` port).

- **Which mailboxes**: an admin with `messaging.mailbox.settings` adds a mailbox
  (`messaging_mailboxes`): *shared*, used by its members only, or *personal*, used by its
  owner only. An admin does not read a shared mailbox without being a member. A mailbox can
  be switched off. It must also be listed for the organization in
  `CONNECT_STAFF_MAILBOX_APP_MAILBOXES` (`<tenant id>=<address>` pairs); otherwise it shows
  as "Not allowed in Microsoft 365" and nothing is read.
- **What a member does** (`messaging.mailbox.use`): folders with unread counts; the list
  (search, unread only, next page); read (From, To, Cc, Bcc, attachments; opening marks it
  read); new mail with To, Cc, Bcc and attachments (3 MB together); reply, reply all and
  forward; move to a folder; mark unread; delete, which moves the message to Deleted Items
  (never a hard delete). Every action is recorded in `messaging_mailbox_actions` with who,
  what and the message id, never the words.
- **Routes**: `/api/v1/tenants/{id}/messaging/mailboxes` (`GET` mine, `GET/POST /settings`,
  `PATCH /settings/{id}`, and per mailbox `/folders`, `/messages`, `/message`,
  `/attachment`, `/send`, `/reply`, `/forward`, `/move`, `/delete`, `/read`). The classic
  Mail screen can use the same routes.
- On a developer's machine a fake mailbox (`integrations/email/fake_staff_mailbox.py`)
  answers, seeded with two made-up messages; tests never call Graph.

**Needs the owner's Microsoft 365 mailbox access**: the Entra app's `Mail.ReadWrite` and
`Mail.Send` application permissions with admin consent, an Exchange application access
policy limiting the app to the chosen mailboxes, `graph_tenant_id`, `graph_client_id` and
`graph_client_secret` in the secret store, and the mailbox list above. Until then the
screen says mail is not set up.

## Channel filter

`GET /messaging/messages?channel=text|email|fax|portal|voice` lists one channel's
messages; the Messages tab has a Channel filter.

## Professionals

A code or invitation to a doctor or a facility (the provider portal) is sent through
`MessagingService.send_to_professional` with the audience `professional`: they are not
contacts, so no contact consent applies; the address is the one the organization keeps for
them.
