"""Resupply: recurring reorder of supplies a contact uses up.

New in wave 5, step 1. A program names the items a client refills and how often each may be
replaced; a payer's own schedule for an item is a rule set of the kind
`replacement_schedule`, approved by a person in `rules`. A contact is enrolled in a program
with the order the equipment came on. The next date of each item is worked out by code
from the last delivered order, the schedule and the payer's rule, never earlier than
allowed. A cycle asks the contact what they need through `messaging`; a recorded
confirmation from the contact or a staff member makes one draft order through `orders`,
once per cycle. `ResupplyService` is the one place an enrolment's or a cycle's status
moves, by a table, with history. It is never gated by organization type, and it imports no
other module.
"""
