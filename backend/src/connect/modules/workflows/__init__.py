"""Workflows: the stages and allowed moves of a kind of record, and each record's place in
them.

New in wave 2, step 4. A module registers a record kind (its owner, the record type, the
named checks its code runs, and its default definition). A definition is one version of a
record type's workflow: its stages (start, working, waiting, done, cancelled) and the
moves between them, with who may make each (a person, an AI employee, a timer), whether a
reason is needed, which named checks must pass, and an optional timer. A person approves a
draft; one version is approved at a time. Each record has one instance: its stage, since
when, and a freeze. `WorkflowService.apply` is the one place a stage changes, with a
history line for every move. The model proposes, code decides: the owner's checks run in
its own code, through a port the host wires. Order status moves run through here; Intake's
case stages are mirrored here. Workflows imports no other module.
"""
