"""Compliance: usage of a delivered device against a required pattern.

New in wave 5, step 2. A monitored device is a delivered item of an order used by a
contact, watched from its setup day. Its daily usage comes from the device maker's system
through the `UsageData` integration port (a local fake only) or is typed from a report.
The pattern ("at least X minutes on Y percent of days within any Z consecutive days in
the first N days") is a rule set of the kind `usage_pattern` a person approves in `rules`;
the calculation is pure code, and every evaluation that changed is kept with the rule
version and its inputs. `ComplianceService` is the one place a device's status moves,
with history. It is never gated by organization type, and it imports no other module.
"""
