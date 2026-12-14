# pyright: reportPrivateUsage=false
"""The data loader against PostgreSQL, wired to every owner module: a synthetic load folder
validated (nothing written), loaded through each owner's own service (every record marked
`legacy` with its `legacy_id`), loaded again (nothing changes), loaded with a changed row
(updated) and a row someone changed meanwhile (a conflict), reconciled; a social security
number column refusing the whole folder, a value like one refusing its row, a wrong
checksum refusing the folder; and the command refusing an organization it does not find.
All names and numbers are invented."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import signal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import payer_service, policy_service
from connect.composition.inventory.wiring import inventory_service
from connect.composition.loader.wiring import loader_with
from connect.composition.payables.wiring import payables_service
from connect.hosts.load import main as load_main
from connect.hosts.load.main import main
from connect.modules.contacts.domain.people import Person
from connect.modules.loader.application.service import LoaderService
from connect.modules.loader.domain.runs import Run
from connect.modules.loader.infrastructure.folder import DiskFolder
from connect.platform.persistence.databases import set_databases
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

PDF = b"%PDF-1.4 synthetic card"


class MemoryFiles:
    def __init__(self) -> None:
        self.kept: dict[str, bytes] = {}

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        self.kept[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.kept[key]


def _csv(rows: list[dict[str, str]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def _folder(root: Path, files: dict[str, list[dict[str, str]]], *, wrong: str = "") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "files").mkdir(exist_ok=True)
    (root / "files" / "card.pdf").write_bytes(PDF)
    listed = []
    for kind, rows in files.items():
        data = _csv(rows)
        (root / f"{kind}.csv").write_bytes(data)
        sha = "0" * 64 if kind == wrong else hashlib.sha256(data).hexdigest()
        listed.append({"kind": kind, "file": f"{kind}.csv", "rows": len(rows), "sha256": sha})
    manifest = {"format": "connect-load/1", "source_system": "Synthetic", "files": listed}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def _records() -> dict[str, list[dict[str, str]]]:
    return {
        "reference_values": [
            {
                "legacy_id": "RV-1",
                "list_owner": "documents",
                "list_key": "document_type",
                "code": "LDC",
                "label": "Loaded card",
                "active": "true",
            },
        ],
        "branches": [
            {
                "legacy_id": "B-1",
                "name": "Synthetic Main",
                "line1": "1 Sample Way",
                "line2": "",
                "city": "Sampleton",
                "state": "FL",
                "zip": "33601",
                "phone": "5555550100",
                "npi": "1234567893",
                "tax_id": "12-3456789",
                "ptan": "",
                "taxonomy_code": "",
                "time_zone": "America/New_York",
                "default_billing": "true",
            },
        ],
        "directory_people": [
            {
                "legacy_id": "D-1",
                "first_name": "Avery",
                "last_name": "Example",
                "npi": "1234567893",
                "credential": "MD",
            },
        ],
        "directory_places": [{"legacy_id": "F-1", "name": "Sample Clinic"}],
        "payers": [{"legacy_id": "P-1", "payer_id": "LDP01", "name": "Loaded Health Plan"}],
        "contacts": [
            {
                "legacy_id": "C-1",
                "first_name": "Riley",
                "last_name": "Synthetic",
                "dob": "1961-02-03",
                "phone": "5555550111",
            },
            {
                "legacy_id": "C-2",
                "first_name": "Jordan",
                "last_name": "Sample",
                "dob": "1970-05-06",
                "phone": "",
            },
        ],
        "contact_links": [
            {
                "legacy_id": "L-1",
                "contact": "C-1",
                "linked_contact": "C-2",
                "kind": "RP",
                "notes": "",
            },
        ],
        "policies": [
            {
                "legacy_id": "PO-1",
                "contact": "C-1",
                "level": "P",
                "payer_id": "LDP01",
                "member_id": "M0001",
                "starts": "2026-01-01",
            },
        ],
        "orders": [
            {
                "legacy_id": "O-1",
                "contact": "C-1",
                "branch": "B-1",
                "self_pay": "false",
                "external_id": "OLD-100",
            },
        ],
        "order_items": [
            {"legacy_id": "OI-1", "order": "O-1", "code": "E0601", "quantity": "1"},
        ],
        "authorizations": [
            {
                "legacy_id": "A-1",
                "order": "O-1",
                "payer_id": "LDP01",
                "kind": "first",
                "channel": "fax",
                "number": "AUTH-1",
            },
        ],
        "documents": [
            {
                "legacy_id": "DOC-1",
                "owner_kind": "contact",
                "owner": "C-1",
                "kind": "LDC",
                "title": "Card",
                "file": "files/card.pdf",
                "content_type": "application/pdf",
                "sha256": hashlib.sha256(PDF).hexdigest(),
            },
        ],
        "inventory_locations": [
            {
                "legacy_id": "LOC-1",
                "code": "MAIN",
                "name": "Main shelf",
                "kind": "warehouse",
                "branch": "B-1",
            },
        ],
        "inventory_items": [{"legacy_id": "IT-1", "code": "MASK-S", "name": "Sample mask"}],
        "inventory_stock": [
            {"legacy_id": "ST-1", "item": "IT-1", "location": "LOC-1", "quantity": "5"},
        ],
        "fee_schedules": [{"legacy_id": "FS-1", "name": "Loaded plan fees", "payer_id": "LDP01"}],
        "fee_lines": [
            {"legacy_id": "FL-1", "schedule": "FS-1", "code": "E0601", "charge_cents": "10000"},
            {"legacy_id": "FL-2", "schedule": "FS-1", "code": "A7030", "charge_cents": "2500"},
        ],
        "vendors": [{"legacy_id": "V-1", "name": "Synthetic Supply", "terms_days": "45"}],
    }


async def _load(tenant_dbs: TenantDatabases, files: MemoryFiles, folder: Path, mode: str) -> Run:
    async with tenant_dbs.session(TENANT) as session:
        loader = loader_with(session, TENANT, files)
        run = await loader.run(TENANT, DiskFolder(folder), mode, run_by="staff test")  # type: ignore[arg-type]
        await session.commit()
        return run


@pytest.mark.isolation
async def test_a_folder_is_validated_loaded_again_and_reconciled(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None, tmp_path: Path
) -> None:
    _tenants(admin_engine, tenant_dbs)
    files = MemoryFiles()
    records = _records()
    folder = _folder(tmp_path / "first", records)

    checked = await _load(tenant_dbs, files, folder, "validate")
    assert checked.status == "validated", checked
    assert checked.counts["contacts"]["created"] == 2 and checked.problem_count == 0
    async with tenant_dbs.session(TENANT) as session:
        assert (
            await contact_service(session).candidates(TENANT, names=["Synthetic"], dob="1961-02-03")
            == []
        )

    loaded = await _load(tenant_dbs, files, folder, "load")
    assert loaded.status == "done", (loaded, loaded.counts)
    async with tenant_dbs.session(TENANT) as session:
        found = await loader_with(session, TENANT, files).problems(TENANT, loaded.id)
        assert found == [], found
    for kind, rows in records.items():
        assert loaded.counts[kind]["created"] == len(rows), (kind, loaded.counts[kind])
    assert len(files.kept) == 1 and next(iter(files.kept.values())) == PDF
    async with tenant_dbs.session(TENANT) as session:
        (riley,) = await contact_service(session).candidates(
            TENANT, names=["Synthetic"], dob="1961-02-03"
        )
        assert riley.source == "legacy" and riley.legacy_id == "C-1"
        payer = await payer_service(session).existing(TENANT, "LDP01")
        assert payer.source == "legacy" and payer.legacy_id == "P-1"
        (policy,) = await policy_service(session).of_contact(TENANT, riley.id)
        assert policy.source == "legacy" and policy.member_id == "M0001"
        vendors, _total = await payables_service(session).vendors(TENANT)
        assert [(v.source, v.legacy_id, v.terms_days) for v in vendors] == [("legacy", "V-1", 45)]
        held, _total = await inventory_service(session).stock(
            TENANT, item_id=None, location_id=None, limit=10, offset=0
        )
        assert sum(s.on_hand for s in held) == 5
        unkeyed = await session.scalar(
            text("SELECT count(*) FROM loader_entries WHERE row_hash !~ '^[0-9a-f]{64}$'")
        )
        assert unkeyed == 0

    again = await _load(tenant_dbs, files, folder, "load")
    assert again.status == "done"
    for kind, rows in records.items():
        assert again.counts[kind]["unchanged"] == len(rows), (kind, again.counts[kind])

    # Someone changes Jordan meanwhile; the files change Riley's phone and Jordan's too.
    async with tenant_dbs.session(TENANT) as session:
        contacts = contact_service(session)
        (jordan,) = await contacts.candidates(TENANT, names=["Sample"], dob="1970-05-06")
        await contacts.change(
            TENANT,
            UUID(int=7),
            jordan.id,
            Person(
                jordan.id,
                TENANT,
                "Jordan",
                "Sample",
                jordan.created_at,
                jordan.updated_at,
                dob="1970-05-06",
                email="jordan@example.test",
            ),
        )
        await session.commit()
    changed = _records()
    changed["contacts"][0]["phone"] = "5555550199"
    changed["contacts"][1]["phone"] = "5555550188"
    second = _folder(tmp_path / "second", changed)
    updated = await _load(tenant_dbs, files, second, "load")
    assert updated.counts["contacts"] == {
        "read": 2,
        "created": 0,
        "updated": 1,
        "unchanged": 0,
        "skipped": 0,
        "conflict": 1,
        "error": 0,
    }
    async with tenant_dbs.session(TENANT) as session:
        loader = loader_with(session, TENANT, files)
        problems = await loader.problems(TENANT, updated.id)
        assert [(p.kind, p.row, p.reason) for p in problems] == [
            ("contacts", 3, "the record changed since it was loaded")
        ]
        (riley,) = await contact_service(session).candidates(
            TENANT, names=["Synthetic"], dob="1961-02-03"
        )
        assert riley.phone == "5555550199"

    reconciled = await _load(tenant_dbs, files, second, "reconcile")
    assert reconciled.status == "done"
    assert reconciled.counts["vendors"]["unchanged"] == 1
    assert reconciled.counts["contacts"]["conflict"] == 1


@pytest.mark.isolation
async def test_social_security_numbers_and_wrong_files_are_refused(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None, tmp_path: Path
) -> None:
    _tenants(admin_engine, tenant_dbs)
    files = MemoryFiles()
    people = [{"legacy_id": "C-9", "first_name": "Casey", "last_name": "Sample", "ssn": "x"}]
    refused = await _load(tenant_dbs, files, _folder(tmp_path / "a", {"contacts": people}), "load")
    assert refused.status == "failed"
    async with tenant_dbs.session(TENANT) as session:
        loader = loader_with(session, TENANT, files)
        (problem,) = await loader.problems(TENANT, refused.id)
        assert problem.field == "ssn" and "not stored" in problem.reason
        assert await contact_service(session).candidates(TENANT, names=["Sample"], dob="") == []

    hidden = [
        {"legacy_id": "C-8", "first_name": "Casey", "last_name": "Sample", "city": "123-45-6789"},
        {"legacy_id": "C-7", "first_name": "Morgan", "last_name": "Sample", "city": ""},
    ]
    partly = await _load(tenant_dbs, files, _folder(tmp_path / "b", {"contacts": hidden}), "load")
    assert partly.status == "done"
    assert partly.counts["contacts"]["error"] == 1 and partly.counts["contacts"]["created"] == 1
    async with tenant_dbs.session(TENANT) as session:
        (problem,) = await loader_with(session, TENANT, files).problems(TENANT, partly.id)
        assert problem.field == "city" and "123" not in problem.reason

    wrong = _folder(
        tmp_path / "c", {"vendors": [{"legacy_id": "V-2", "name": "X"}]}, wrong="vendors"
    )
    failed = await _load(tenant_dbs, files, wrong, "validate")
    assert failed.status == "failed" and failed.problem_count == 1


@pytest.mark.isolation
async def test_the_command_refuses_an_organization_it_does_not_find(
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    database_urls: DatabaseUrls,
    clean_database: None,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _tenants(admin_engine, tenant_dbs)
    settings = database_urls.settings()
    folder = _folder(tmp_path / "x", {"vendors": [{"legacy_id": "V-1", "name": "X"}]})
    code = main(["validate", "--tenant", "nobody", "--folder", str(folder)], settings=settings)
    assert code == 2 and "no active organization" in capsys.readouterr().err


def _command(settings: object, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    """`connect-load` as staff run it: arguments parsed, run, report printed. Each call
    starts with no cached databases, as a new process would."""
    code = main(list(args), settings=settings)  # type: ignore[arg-type]
    asyncio.run(set_databases(None))
    return code, capsys.readouterr().out


def _counts(report: str, kind: str) -> str:
    return next(
        line.split(":", 1)[1].strip() for line in report.splitlines() if f" {kind}:" in line
    )


@pytest.mark.isolation
def test_the_command_validates_loads_reloads_and_reconciles_from_its_arguments(
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    database_urls: DatabaseUrls,
    clean_database: None,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    files = MemoryFiles()
    monkeypatch.setattr(load_main, "object_store", lambda _settings: files)
    settings = database_urls.settings()
    records = _records()
    first = str(_folder(tmp_path / "first", records))
    tenant = ["--tenant", str(TENANT), "--by", "staff test"]

    code, out = _command(settings, capsys, "validate", *tenant, "--folder", first)
    assert code == 0 and "validate validated" in out and "problems: 0" in out
    assert _counts(out, "contacts") == "read 2, created 2"

    code, out = _command(settings, capsys, "load", *tenant, "--folder", first)
    assert code == 0 and "load done" in out
    assert _counts(out, "fee_lines") == "read 2, created 2"
    assert _counts(out, "vendors") == "read 1, created 1"

    code, out = _command(settings, capsys, "load", *tenant, "--folder", first)
    assert code == 0 and "created" not in out and "updated" not in out
    assert _counts(out, "contacts") == "read 2, unchanged 2"

    changed = _records()
    changed["contacts"][0]["phone"] = "5555550199"
    changed["vendors"][0]["terms_days"] = "60"
    second = str(_folder(tmp_path / "second", changed))
    code, out = _command(settings, capsys, "load", *tenant, "--folder", second)
    assert code == 0
    assert _counts(out, "contacts") == "read 2, updated 1, unchanged 1"
    assert _counts(out, "vendors") == "read 1, updated 1"

    code, out = _command(settings, capsys, "reconcile", *tenant, "--folder", second)
    assert code == 0 and "reconcile done" in out
    assert _counts(out, "contacts") == "read 2, unchanged 2"

    code, out = _command(settings, capsys, "runs", "--tenant", str(TENANT))
    assert code == 0 and out.count("\nrun ") + out.startswith("run ") == 5
    newest = out.split()[1].rstrip(":")
    code, out = _command(settings, capsys, "problems", "--tenant", str(TENANT), "--run", newest)
    assert (code, out.strip()) == (0, "no problems")
    code, _out = _command(
        settings, capsys, "problems", "--tenant", str(TENANT), "--run", str(UUID(int=9))
    )
    assert code == 2


@pytest.mark.isolation
def test_ctrl_c_cancels_a_load_and_keeps_the_kinds_already_committed(
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    database_urls: DatabaseUrls,
    clean_database: None,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    monkeypatch.setattr(load_main, "object_store", lambda _settings: MemoryFiles())
    original = LoaderService._load_kind

    async def interrupted(self: LoaderService, tenant_id: UUID, spec: Any, *rest: Any) -> None:
        if spec.kind == "contacts":
            # As a person pressing Ctrl+C: asyncio.run turns SIGINT into a cancellation.
            signal.raise_signal(signal.SIGINT)
            await asyncio.sleep(0)
        await original(self, tenant_id, spec, *rest)

    monkeypatch.setattr(LoaderService, "_load_kind", interrupted)
    folder = str(_folder(tmp_path / "first", _records()))
    code, out = _command(
        database_urls.settings(), capsys, "load", "--tenant", str(TENANT), "--folder", folder
    )
    assert code == 1 and "load cancelled (cancelled by the person who ran it)" in out

    async def kept() -> tuple[int, int]:
        async with tenant_dbs.session(TENANT) as session:
            payers = await session.scalar(
                text("SELECT count(*) FROM loader_entries WHERE kind = 'payers'")
            )
            people = await session.scalar(
                text("SELECT count(*) FROM loader_entries WHERE kind = 'contacts'")
            )
            return int(payers or 0), int(people or 0)

    assert asyncio.run(kept()) == (1, 0)
