"""Where a US zip code area is, for the distance from a patient to a branch. Offline only.

`ZIP3_CENTROIDS` maps the first three digits of a zip code to the latitude and longitude
of the middle of that area. It comes from the US Census Bureau's ZCTA Gazetteer file
(public domain), grouped by the first three digits (`zip3_table.py`, filled on 1 December
2026 by the owner's decision). Nothing is fetched when it runs. A zip area the table does
not know (a military or a new zip) falls back to the zip code, then the first three
digits, then the state, then the default branch (see `domain/branch_choice.py`), and the
screen says which.
"""

from __future__ import annotations

from collections.abc import Mapping

from connect.modules.intake.domain.zip3_table import ZIP3_TABLE

ZIP3_CENTROIDS: Mapping[str, tuple[float, float]] = ZIP3_TABLE
