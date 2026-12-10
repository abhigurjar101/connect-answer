"""Coverage: the payers a client bills, and a person's insurance policies, eligibility
results and authorizations.

The payer list moved from Intake in wave 1, step 4; policies, eligibility results and
authorizations in step 6. A payer is business data; the rest is a person's medical data,
sealed where it is sensitive. Coverage is a module a client has or does not have; it is
never tied to an organization type. Any module or AI employee reaches it through ports its
host wires to the services in pplication.
"""
