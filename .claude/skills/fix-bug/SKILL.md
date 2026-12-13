---
name: fix-bug
description: Fixes one Connect Answer defect - reproduce with a failing test first, smallest fix, verify gate, lane, review. Use when the user reports a bug, wrong value, error, regression or failing behaviour in this repository without asking for new behaviour.
---

# Fix a bug

One symptom, one cause, one failing test, one fix.

1. **Reproduce.** Write down the symptom, the expected behaviour and where the rule is defined (AIDocs, blueprint decision, module note). If the expected behaviour is not written anywhere, ask the user before changing it.
2. **Find the writer.** Trace the wrong value to the single place that produces it. Read before guessing; list each hypothesis you ruled out.
3. **Failing test first.** Add a test that fails for the reported reason, in the module's `tests/` or `backend/tests/unit|integration`. Run it and show it fail. Integration tests need `CONNECT_TEST_DATABASE_URL`.
4. **Smallest fix.** Change only what makes the test pass. No refactors, no drive-by changes.
5. **Lane.** `uv run --frozen python scripts/factory/lanes.py`. A one-line fix in billing, tenancy, identity, PHI handling or a migration is **red**: show the user the fix and its test before committing.
6. **Gate.** Run the `verify` skill.
7. **Review.** For amber or red, dispatch the `reviewer` agent.
8. **Report.** Symptom, cause (file:line), test, fix, verify summary, lane.
9. **Learn.** If this class of bug could recur, run `factory-grow` and propose a protected invariant or a new check.

If the fix needs a new table, column, endpoint or rule change, stop: it is a change, not a bug fix. Use `deliver-change`.
