"""CRM: the relationship with the businesses and people that send a client work.

New in wave 6, step 1. An account is a `directory` person or place, named by its id; crm
adds only the relationship: the owner (one of the organization's people), territory, tier
and status (prospect, active, dormant, lost) with history; the contacts at the account and
their role; activities (visit, call, email, lunch, drop-off, note) with outcome and
follow-up; visit plans per rep and day, a stop optionally booked through scheduling;
goals per rep and period; tasks through the work queue. Referral counts are read from
orders through a port and never copied. A job raises a "Needs you" item when an account
that used to refer has gone quiet. `CrmService` is the one place a status moves, with
history. It is never gated by organization type, and it imports no other module.
"""
