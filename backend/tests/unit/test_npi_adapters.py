"""The public practitioner data adapters: CMS's Order and Referring file and NPPES. No real
call is made: `httpx.MockTransport` stands in. All data is invented."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from connect.integrations.npi.nppes import NppesRegistry, build_nppes
from connect.integrations.npi.order_referring import (
    OrderReferringApi,
    OrderReferringFile,
    build_order_referring,
    dme_eligible,
)
from connect.integrations.ports import NotConnected, OutsideSystemError

FILE = (
    "NPI,LAST_NAME,FIRST_NAME,PARTB,DME,HHA,PMD,HOSPICE\n"
    "1999999984,EXAMPLESON,PAT,Y,Y,N,Y,N\n"
    "1888888885,OTHERDOC,SAM,Y,N,N,N,N\n"
    "BAD,ROW,X,Y,Y,Y,Y,Y\n"
)


def test_only_rows_that_may_order_dme_are_kept() -> None:
    import csv
    import io

    rows = dme_eligible(csv.DictReader(io.StringIO(FILE)))
    assert rows == {"1999999984": ("Pat", "Exampleson")}


def test_the_file_from_a_url_is_read_once_and_kept() -> None:
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, text=FILE)

    clock = [0.0]
    source = OrderReferringFile(
        "https://data.example.test/order-referring.csv",
        transport=httpx.MockTransport(answer),
        clock=lambda: clock[0],
    )
    enrolled = source.ordering("1999999984")
    assert (enrolled.enrolled, enrolled.last_name) == (True, "Exampleson")
    assert not source.ordering("1888888885").enrolled
    assert len(calls) == 1
    clock[0] += 25 * 3600
    source.ordering("1999999984")
    assert len(calls) == 2


def test_the_file_from_a_path(tmp_path: Path) -> None:
    path = tmp_path / "order_referring.csv"
    path.write_text(FILE, encoding="utf-8")
    assert OrderReferringFile(str(path)).ordering("1999999984").enrolled
    with pytest.raises(NotConnected):
        OrderReferringFile(str(tmp_path / "missing.csv")).ordering("1999999984")


def test_a_failing_download_is_an_outside_error_and_no_setting_is_no_adapter() -> None:
    source = OrderReferringFile(
        "https://data.example.test/x.csv",
        transport=httpx.MockTransport(lambda request: httpx.Response(503)),
    )
    with pytest.raises(OutsideSystemError):
        source.ordering("1999999984")
    assert build_order_referring("") is None
    assert build_nppes("  ") is None


API = "https://data.example.test/data-api/v1/dataset/abc/data"


def test_the_cms_data_api_is_asked_one_npi_at_a_time_and_kept() -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        npi = request.url.params.get("filter[NPI]", "")
        asked.append(npi)
        if npi == "1999999984":
            row = {"NPI": npi, "LAST_NAME": "EXAMPLESON", "FIRST_NAME": "PAT", "DME": "Y"}
            return httpx.Response(200, json=[row])
        if npi == "1888888885":
            row = {"NPI": npi, "LAST_NAME": "OTHERDOC", "FIRST_NAME": "SAM", "DME": "N"}
            return httpx.Response(200, json=[row])
        return httpx.Response(200, json=[])

    clock = [0.0]
    source = build_order_referring(API)
    assert isinstance(source, OrderReferringApi)
    source = OrderReferringApi(API, transport=httpx.MockTransport(answer), clock=lambda: clock[0])
    enrolled = source.ordering("1999999984")
    assert (enrolled.enrolled, enrolled.first_name, enrolled.last_name) == (
        True,
        "Pat",
        "Exampleson",
    )
    assert not source.ordering("1888888885").enrolled  # in the file, but may not order DME
    assert not source.ordering("1777777776").enrolled  # not in the file at all
    source.ordering("1999999984")
    assert asked == ["1999999984", "1888888885", "1777777776"]  # the repeat was kept
    clock[0] += 25 * 3600
    source.ordering("1999999984")
    assert asked[-1] == "1999999984"
    assert not source.ordering("123").enrolled and asked[-1] == "1999999984"  # not even asked


def test_a_failing_cms_data_api_is_an_outside_error() -> None:
    for reply in (
        httpx.Response(503),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={}),
    ):
        source = OrderReferringApi(API, transport=httpx.MockTransport(lambda request, r=reply: r))
        with pytest.raises(OutsideSystemError):
            source.ordering("1999999984")


def test_nppes_sends_only_the_npi_and_reads_the_name() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "result_count": 1,
                "results": [
                    {
                        "number": "1999999984",
                        "enumeration_type": "NPI-1",
                        "basic": {"first_name": "PAT", "last_name": "EXAMPLESON", "status": "A"},
                    }
                ],
            },
        )

    registry = NppesRegistry("https://npi.example.test/api/", transport=httpx.MockTransport(answer))
    record = registry.lookup("1999999984")
    assert (record.found, record.active, record.last_name) == (True, True, "Exampleson")
    assert dict(seen[0].url.params) == {"version": "2.1", "number": "1999999984"}


def test_nppes_not_found_and_errors() -> None:
    empty = NppesRegistry(
        "https://npi.example.test/api/",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"result_count": 0, "results": []})
        ),
    )
    assert not empty.lookup("1999999984").found
    assert not empty.lookup("123").found
    down = NppesRegistry(
        "https://npi.example.test/api/",
        transport=httpx.MockTransport(lambda request: httpx.Response(500)),
    )
    with pytest.raises(OutsideSystemError):
        down.lookup("1999999984")
