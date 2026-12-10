# pyright: reportPrivateUsage=false
"""Intake's field checks and learning items against PostgreSQL (t_0051): what is kept reads
back, patient values are sealed, and the checks on kinds and sources hold. Synthetic data."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import TENANT, _tenants

from connect.modules.intake.domain.quality import FieldCheck, LearningItem
from connect.modules.intake.infrastructure.learning_repository import SqlLearning
from connect.modules.intake.tests.fakes import NOW, USER
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


async def test_field_checks_and_learning_items_keep_patient_values_sealed(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    case_id, fax_id = uuid4(), uuid4()
    async with tenant_dbs.session(TENANT) as session:
        learning = SqlLearning(session)
        await learning.add_checks(
            [
                FieldCheck(
                    id=uuid4(),
                    tenant_id=TENANT,
                    case_id=case_id,
                    at=NOW,
                    field="member_id",
                    document="prescription",
                    method="both",
                    level="high",
                    right=False,
                    source="review",
                    by=USER,
                    fax_id=fax_id,
                    before=("ZZT0001234",),
                    after=("ZZT0009999",),
                    label="Policy #",
                ),
                FieldCheck(
                    id=uuid4(),
                    tenant_id=TENANT,
                    case_id=case_id,
                    at=NOW - timedelta(days=40),
                    field="patient_dob",
                    document="none",
                    method="asked",
                    level=None,
                    right=True,
                    source="audit",
                ),
            ]
        )
        item = LearningItem(
            uuid4(),
            TENANT,
            "golden_case",
            str(case_id),
            "approved",
            NOW,
            NOW,
            case_id=case_id,
            by=USER,
            data={"name": "from-in-000001", "fields": 3},
            sealed={"case": {"pages": [{"n": 1, "l": [["Patient: Testa Sampleton", 0, 0, 1, 1]]}]}},
        )
        await learning.add_item(item)
        await session.commit()

        found = await learning.checks(
            TENANT, since=NOW - timedelta(days=30), until=NOW + timedelta(1)
        )
        assert [(c.field, c.right, c.before, c.after, c.label) for c in found] == [
            ("member_id", False, ("ZZT0001234",), ("ZZT0009999",), "Policy #")
        ]
        # For counting only (the accuracy report): the same checks, nothing sealed opened.
        counted = await learning.checks(
            TENANT, since=NOW - timedelta(days=30), until=NOW + timedelta(1), opened=False
        )
        assert [(c.id, c.field, c.right, c.before, c.after, c.label) for c in counted] == [
            (found[0].id, "member_id", False, (), (), "")
        ]
        kept = await learning.item_by_key(TENANT, "golden_case", str(case_id))
        assert kept is not None and kept.sealed == item.sealed and kept.data == item.data
        assert [i.id for i in await learning.items(TENANT, "golden_case", state="approved")] == [
            item.id
        ]

        raw = (
            await session.execute(
                text("SELECT detail_sealed FROM intake_field_checks WHERE field = 'member_id'")
            )
        ).scalar_one()
        assert b"ZZT0001234" not in bytes(raw) and b"Policy" not in bytes(raw)
        sealed = (
            await session.execute(
                text("SELECT sealed FROM intake_learning WHERE id = :i"), {"i": item.id}
            )
        ).scalar_one()
        assert b"Sampleton" not in bytes(sealed)

        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO intake_field_checks (id, tenant_id, case_id, at, field, document,"
                    " method, is_right, source) VALUES (:i, :t, :c, now(), 'x', 'none', 'both',"
                    " true, 'guess')"
                ),
                {"i": uuid4(), "t": TENANT, "c": case_id},
            )
        await session.rollback()
