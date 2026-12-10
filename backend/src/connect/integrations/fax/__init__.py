"""Fax vendors a client may choose instead of a Microsoft 365 mailbox: eFax and Faxage.

Each adapter is both a `FaxInbox` (received faxes since a time, the PDF, marked handled)
and a `FaxSender` (a PDF to a number, with our idempotency key). Each request and each
answer is shaped by a small function of its own (`*_request`, `*_of`), so a shape is changed
in one place once a real account shows it.

Every shape here is UNPROVEN: written from the vendors' public documentation as we know it,
tested only against `httpx.MockTransport` answers. No real account has been called.

Each client's account is kept in the platform's secret store, one secret per client and
vendor (`credentials.py`), never in tenant tables, never logged. Which route a client uses
(mailbox, eFax or Faxage) is the client's own Intake setting; every vendor route is off
until the platform switch `intake_fax_vendors_enabled` is on and the client chose it.
"""
