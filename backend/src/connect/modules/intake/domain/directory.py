"""The client's directories of doctors and facilities, in Intake's words.

The records and their rules belong to the shared `directory` module since wave 1, step 3:
a doctor is one of its outside people, a facility one of its outside places. This module
names them as Intake's code always has. Intake reads and changes entries through the
`Directory` port in `application/ports.py`, which the host wires to the directory service.
"""

from __future__ import annotations

from connect.modules.directory.domain.entries import (
    CREDENTIALS,
    NPI_PREFIX,
    EntrySource,
    MatchedBy,
    Person,
    PersonMatch,
    Place,
    PlaceMatch,
    clean_npi,
    clean_person,
    clean_phone,
    clean_place,
    clean_website,
    find_person,
    find_place,
    name_key,
    npi_valid,
    person_duplicate,
    person_matches,
    place_duplicate,
    place_matches,
    search_terms,
    split_name,
    written_phone,
)

__all__ = [
    "CREDENTIALS",
    "NPI_PREFIX",
    "DirectorySource",
    "Doctor",
    "DoctorMatch",
    "Facility",
    "FacilityMatch",
    "MatchedBy",
    "clean_doctor",
    "clean_facility",
    "clean_npi",
    "clean_phone",
    "clean_website",
    "doctor_duplicate",
    "doctor_matches",
    "facility_duplicate",
    "facility_matches",
    "find_doctor",
    "find_facility",
    "name_key",
    "npi_valid",
    "search_terms",
    "split_name",
    "written_phone",
]

DirectorySource = EntrySource
Doctor = Person
Facility = Place
DoctorMatch = PersonMatch
FacilityMatch = PlaceMatch
clean_doctor = clean_person
clean_facility = clean_place
doctor_duplicate = person_duplicate
facility_duplicate = place_duplicate
doctor_matches = person_matches
facility_matches = place_matches
find_doctor = find_person
find_facility = find_place
