"""Reporting: named reports each module defines, run, paged and exported in one place.

New in wave 6, step 3. A report is defined in code by the module that owns its records:
its id, title, owner, the permission it needs, typed parameters, typed columns (a column
may need a medical permission of its own) and the query function the owner provides.
The host gathers the definitions; `reporting` keeps the registry, checks the person's
permissions, parses the parameters, runs the owner's query, sorts and pages the rows,
streams a CSV export whose cells cannot start a formula, and keeps each person's saved
views and dashboards of counters. It never reads another module's tables, never takes
SQL or an expression from the browser, and imports no other module.
"""
