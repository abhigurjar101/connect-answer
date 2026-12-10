"""Orders: what a client's contact asked for, as items of an order type, with its dates,
branch and status, the status moves with their history, and the checks an order must pass
before it moves.

New in wave 1, step 8. The generic part holds no medical field: diagnoses, an item's notes
and medical necessity sit in a sealed medical part behind their own permission. One place
owns status moves (`OrderService.move`), from a table of allowed moves. Any module or AI
employee reaches orders through a port its host wires to `OrderService`; Intake's cases
point at their orders.
"""
