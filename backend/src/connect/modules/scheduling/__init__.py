"""Scheduling: resources, their working hours, holidays and time off, appointment types,
free slots and appointments on any record.

New in wave 3, step 1. A resource is a person, a vehicle, a room or a team of a branch,
with how many appointments it takes at one time. Its working hours, else its branch's,
less the holidays and time off, give the free slots. An appointment names its record by a
type and an id (an order, an Intake case), its contact, an address snapshot (sealed) and a
window kept in UTC with the branch's time zone. `SchedulingService` is the one place an
appointment is booked and its status moves, by a table of allowed moves, with history. The
database itself refuses two appointments on one seat of a resource at overlapping times.
Reminders and confirmations leave through `messaging` by a port; scheduling imports no
other module. Intake's setup times are kept here.
"""
