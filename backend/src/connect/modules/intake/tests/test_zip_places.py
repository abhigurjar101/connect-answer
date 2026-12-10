"""The Census zip area table, and the nearest branch by real miles (owner, 1 Dec 2026)."""

from __future__ import annotations

from uuid import uuid4

from connect.modules.intake.domain.branch_choice import BranchOffice, suggest_branch
from connect.modules.intake.domain.zip_places import ZIP3_CENTROIDS


def test_the_table_covers_the_country() -> None:
    assert len(ZIP3_CENTROIDS) > 850
    for area, (lat, lon) in ZIP3_CENTROIDS.items():
        assert len(area) == 3 and area.isdigit()
        assert -15.0 < lat < 72.0 and (-180.0 < lon < -60.0 or 140.0 < lon < 180.0)
    # A few well-known places, within half a degree.
    for area, (lat, lon) in {
        "100": (40.77, -73.97),  # Manhattan
        "331": (25.77, -80.28),  # Miami
        "370": (36.12, -86.86),  # Nashville area
        "900": (34.04, -118.31),  # Los Angeles
    }.items():
        found = ZIP3_CENTROIDS[area]
        assert abs(found[0] - lat) < 0.5 and abs(found[1] - lon) < 0.5


def test_the_nearest_branch_is_measured_in_miles() -> None:
    nashville = BranchOffice(uuid4(), "Nashville", zip="37203", state="TN")
    memphis = BranchOffice(uuid4(), "Memphis", zip="38103", state="TN", default=True)
    found = suggest_branch([memphis, nashville], patient_zip="37064", patient_state="TN")
    assert found.method == "distance"
    assert found.branch == nashville
    assert found.miles is not None and found.miles < 60


def test_two_branches_in_the_same_area_go_to_the_patients_own_zip() -> None:
    downtown = BranchOffice(uuid4(), "Downtown", zip="37203", state="TN", default=True)
    east = BranchOffice(uuid4(), "East", zip="37206", state="TN")
    found = suggest_branch([downtown, east], patient_zip="37206", patient_state="TN")
    assert found.method == "distance"
    assert found.branch == east
