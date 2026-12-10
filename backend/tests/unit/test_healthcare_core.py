"""Healthcare Core's outside lists and scheduled refreshes, with nothing downloaded: the
OIG LEIE adapter reads a copy on disk or a faked https answer, keeps no birth date and
matches by NPI or by name; switched off it is not built; SAM.gov needs an account; the
ICD-10 refresh writes nothing for the same file and does nothing while switched off; and
the directory's exclusion routes with their permissions. All names and numbers are
invented."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.hosts.scheduler.icd import load_icd_download, refresh_icd10_codes
from connect.integrations.exclusions.fake import FakeExclusionList
from connect.integrations.exclusions.oig_leie import OigLeieFile, build_oig_leie
from connect.integrations.exclusions.sam import NEEDS_ACCOUNT, SamExclusions
from connect.integrations.ports import (
    ExclusionEntry,
    ExclusionQuery,
    NotConnected,
    OutsideSystemError,
)
from connect.modules.directory.api.dependencies import DirectoryClient, get_directory
from connect.modules.directory.api.permissions import CHANGE, SEE
from connect.modules.directory.application.exclusions import ExclusionService
from connect.modules.directory.application.groups import GroupService
from connect.modules.directory.application.registry import RegistryService
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.lists import DEFAULT_LISTS
from connect.modules.directory.tests.fakes import FixedLists, MemoryDirectoryStore, MemoryGroupStore
from connect.modules.directory.tests.test_exclusions import MemoryChecks, MemoryReview
from connect.modules.reference.application.icd import IcdLookup
from connect.modules.reference.domain.icd import IcdCode
from connect.modules.reference.tests.test_icd import MemoryIcd
from connect.platform.common.errors import PermissionDeniedError, ValidationError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/directory"
HEADER = (
    "LASTNAME,FIRSTNAME,MIDNAME,BUSNAME,GENERAL,SPECIALTY,UPIN,NPI,DOB,ADDRESS,CITY,STATE,"
    "ZIP,EXCLTYPE,EXCLDATE,REINDATE,WAIVERDATE,WVRSTATE"
)
LIST_CSV = "\n".join(
    (
        HEADER,
        "FIXTURE,RILEY,,,IND- LIC HC SERV PRO,FAMILY PRACTICE,,1999999984,19700101,"
        "1 SAMPLE WAY,FAKETOWN,VA,22030,1128a1,20200319,00000000,00000000,",
        "EXAMPLESON,PAT,,,IND- LIC HC SERV PRO,NURSE,,0000000000,19800101,"
        "2 SAMPLE WAY,FAKETOWN,VA,22030,1128b4,20190101,00000000,00000000,",
        ",,,SAMPLE SUPPLY CO,BUSINESS,DME,,,,3 SAMPLE WAY,FAKETOWN,VA,22030,1128b7,20180101,"
        "00000000,00000000,",
    )
)


def test_the_oig_list_is_read_from_a_copy_on_disk_without_the_birth_date(tmp_path: Path) -> None:
    copy = tmp_path / "UPDATED.csv"
    copy.write_text(LIST_CSV, encoding="utf-8")
    oig = OigLeieFile(str(copy))
    by_npi = oig.screen(ExclusionQuery(npi="1999999984", first_name="Riley", last_name="Nobody"))
    [riley] = by_npi.entries
    assert (riley.matched_by, riley.last_name, riley.excluded_on) == (
        "npi",
        "Fixture",
        "2020-03-19",
    )
    assert "1970" not in repr(riley) and "SAMPLE WAY" not in repr(riley)
    # No NPI on the list: matched by name, which may be someone else.
    [pat] = oig.screen(ExclusionQuery(first_name="pat", last_name="EXAMPLESON")).entries
    assert pat.matched_by == "name" and pat.npi == ""
    [shop] = oig.screen(ExclusionQuery(organization="Sample Supply Co")).entries
    assert shop.exclusion_type == "1128b7"
    assert oig.screen(ExclusionQuery(npi="1234567893", last_name="Else")).entries == ()


def test_the_oig_list_over_https_is_fetched_once_and_failures_are_errors() -> None:
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=LIST_CSV)

    oig = OigLeieFile(
        "https://lists.example.test/UPDATED.csv", transport=httpx.MockTransport(answer)
    )
    oig.screen(ExclusionQuery(npi="1999999984"))
    oig.screen(ExclusionQuery(last_name="Exampleson", first_name="Pat"))
    assert calls == ["https://lists.example.test/UPDATED.csv"]
    down = OigLeieFile(
        "https://lists.example.test/UPDATED.csv",
        transport=httpx.MockTransport(lambda request: httpx.Response(503)),
    )
    with pytest.raises(OutsideSystemError):
        down.screen(ExclusionQuery(npi="1999999984"))
    with pytest.raises(NotConnected):
        OigLeieFile("C:/nowhere/UPDATED.csv").screen(ExclusionQuery(npi="1999999984"))


def test_switched_off_lists_are_not_built_and_sam_gov_needs_an_account() -> None:
    assert build_oig_leie("") is None and build_oig_leie(" OFF ") is None
    assert isinstance(build_oig_leie("https://lists.example.test/UPDATED.csv"), OigLeieFile)
    with pytest.raises(NotConnected, match="account"):
        SamExclusions().screen(ExclusionQuery(npi="1999999984"))
    assert "account" in NEEDS_ACCOUNT


ORDER_FILE = (
    b"00001 A00     0 Cholera                                                      Cholera\n"
    b"00002 A000    1 Cholera due to Vibrio cholerae 01, biovar cholerae           "
    b"Cholera due to Vibrio cholerae 01, biovar cholerae\n"
)


async def test_the_icd_refresh_skips_the_same_file_and_does_nothing_while_off() -> None:
    found = await load_icd_download("copy.txt", fetch=lambda where: ORDER_FILE)
    assert [c.code for c in found] == ["A00", "A00.0"]
    store = MemoryIcd()
    lookup = IcdLookup(store)
    first = await lookup.refresh(TENANT, found, source="2027.zip")
    assert (first.kept, first.skipped) == (2, False)
    again = await lookup.refresh(TENANT, [IcdCode("A00", "Cholera")], source="2027.zip")
    assert again.skipped and len(store.kept) == 2
    with pytest.raises(ValidationError):
        await lookup.refresh(TENANT, [], source="2028.zip")

    def never(where: str) -> bytes:
        raise AssertionError("nothing is fetched while switched off")

    off = await refresh_icd10_codes(Settings(env="local"), fetch=never)
    assert (off.tried, off.handled) == (0, 0)


# ---- the directory's exclusion routes ------------------------------------------------


def _headers() -> dict[str, str]:
    return {
        "x-connect-dev-kind": "client",
        "x-connect-dev-user-id": str(USER),
        "x-connect-dev-email": "person@example.test",
        "x-connect-dev-tenant-ids": str(TENANT),
    }


class Rig:
    def __init__(self, *entries: ExclusionEntry, configured: bool = True) -> None:
        self.app = create_app(Settings(env="local", auth_dev_bypass=True, anthropic_api_key=""))
        self.client = TestClient(self.app)
        self.may_change = True
        self.review = MemoryReview()
        service = DirectoryService(MemoryDirectoryStore(), FixedLists(DEFAULT_LISTS))
        lists = (FakeExclusionList(list(entries)),) if configured else ()
        exclusions = ExclusionService(service, MemoryChecks(), lists=lists, review=self.review)

        async def directory() -> DirectoryClient:
            return DirectoryClient(
                tenant_id=TENANT,
                user_id=USER,
                service=service,
                groups=GroupService(service, MemoryGroupStore()),
                registry=RegistryService(service, search=None, enrollment=None),
                exclusions=exclusions,
            )

        async def see() -> None:
            return None

        async def change() -> None:
            if not self.may_change:
                raise PermissionDeniedError("your permissions do not allow this")

        self.app.dependency_overrides[get_directory] = directory
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = see
        self.app.dependency_overrides[CHANGE["dependencies"][0].dependency] = change

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers())


LISTED = ExclusionEntry(last_name="Exampleson", first_name="Pat", npi="1999999984")


def test_a_doctor_is_screened_and_a_possible_match_is_reviewed_over_http() -> None:
    rig = Rig(LISTED)
    person = rig.call(
        "POST", "/people", {"first_name": "Pat", "last_name": "Exampleson", "npi": "1999999984"}
    ).json()
    empty = rig.call("GET", f"/people/{person['id']}/exclusions").json()
    assert (empty["configured"], empty["latest"], empty["history"]) == (True, None, [])
    screened = rig.call("POST", f"/people/{person['id']}/exclusions/check")
    assert screened.status_code == 200, screened.text
    latest = screened.json()["latest"]
    assert (latest["outcome"], latest["needs_review"], latest["source_label"]) == (
        "possible_match",
        True,
        "OIG exclusion list (LEIE)",
    )
    assert latest["matches"][0]["matched_by"] == "npi" and len(rig.review.raised) == 1
    rig.may_change = False
    denied = rig.call(
        "POST", f"/exclusion-checks/{latest['id']}/review", {"decision": "cleared", "note": "x"}
    )
    assert denied.status_code == 403
    rig.may_change = True
    reviewed = rig.call(
        "POST",
        f"/exclusion-checks/{latest['id']}/review",
        {"decision": "cleared", "note": "Different state and birth year on the list."},
    ).json()
    assert reviewed["latest"]["outcome"] == "cleared" and len(reviewed["history"]) == 2
    many = rig.call("GET", f"/exclusions/latest?person_ids={person['id']}").json()
    assert many["items"][person["id"]]["outcome"] == "cleared"


def test_screening_with_no_list_switched_on_says_so() -> None:
    rig = Rig(configured=False)
    person = rig.call("POST", "/people", {"first_name": "Riley", "last_name": "Fixture"}).json()
    status = rig.call("POST", f"/people/{person['id']}/exclusions/check").json()
    assert status["configured"] is False and status["latest"]["outcome"] == "not_checked"
