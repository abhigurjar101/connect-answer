# Factory log

One row per delivered change, added by the `factory-grow` skill. Leave a cell blank rather than guess. No PHI, tenant data or secrets.

Columns: verify rounds = verify runs until green; review findings = fixed / judged false; rework = changes requested after the PR opened; human minutes = a person's time on this change (asking, reviewing, approving).

| Date | Change (PR or work item) | Lane | Verify rounds | Review findings (fixed/false) | Rework after PR | Human minutes | Lesson |
|---|---|---|---|---|---|---|---|
| 2026-12-13 | Factory stage 1 set up (lanes, verify gate, guard, skills, roles) | red | 2 | | | | First full run found verify.py called the WSL bash stub on Windows; fixed to use Git Bash and no shell for OpenAPI |
