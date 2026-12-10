"""Payables: what a client owes its own suppliers, and the record of paying them.

New in wave 6, step 2. Vendors (no bank details are ever kept: only a sealed remittance
note and the name of a secret in the secret store), purchase orders with their lines and
status, receiving against a purchase order (stock comes in through inventory's own
service, once per receipt), vendor bills with their lines, the three-way match of order,
receipt and bill within the settings' tolerances (a mismatch is raised in the work
queue), approval with limits per role and two different people above a threshold,
payments recorded as a person reports them (this system moves no money), vendor credits,
and an append-only ledger from which each vendor's balance and aging are worked out.
`PayablesService` is the one place a status moves, with history. It is never gated by
organization type, and it imports no other module.
"""
