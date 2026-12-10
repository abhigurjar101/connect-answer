"""The work queue: notes, tasks and "Needs you" items on any record.

New in wave 1, step 9. A note, task or item names its record as a type and an id, so any
module or AI employee can put work on any record. A note is never deleted and is corrected
only by its author in its first 15 minutes; a task keeps the history of who did what; an
item is raised and settled by the module that needs a person. Any module reaches the work
queue through a port its host wires to `WorkQueueService`; Intake's "Needs you" items,
notes and seen marks are kept here.
"""
