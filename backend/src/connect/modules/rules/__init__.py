"""Rules: versioned rule sets a client owns, that a person approves before code uses them.

New in wave 2, step 2. A module registers its kinds of rule set (a key, the scope keys a set
may name, a schema to show and a validator in code). A rule set is one version of the rules
of one kind for one scope (generic keys and values, such as an item code or a payer id):
a draft, then approved by a person from a date, then retired. Only one approved version of
an owner's kind and scope is current on any day, every version is kept, and every change is
a line of history. An AI employee may only propose a draft; a person approves it. The model
proposes, code decides: a lookup picks the most specific current set, and the owner's own
code applies it. Intake's qualification rules are kept here; any module reaches rules
through a port its host wires to `RuleService`.
"""
