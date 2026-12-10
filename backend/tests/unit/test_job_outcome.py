"""What a job run that works organization by organization is recorded as."""

from uuid import UUID

import pytest
from structlog.testing import capture_logs

from connect.platform.jobs import (
    ItemsFailed,
    OrganizationFailure,
    TenantPass,
    each_tenant,
    run_state,
)

A = UUID("0b000000-0000-4000-8000-00000000000a")
B = UUID("0b000000-0000-4000-8000-00000000000b")
C = UUID("0b000000-0000-4000-8000-00000000000c")


@pytest.mark.parametrize(
    ("tried", "failed", "state"),
    [
        (0, 0, "succeeded"),  # no organization had anything to do
        (3, 0, "succeeded"),
        (3, 1, "partial"),
        (3, 2, "partial"),
        (3, 3, "failed"),
        (1, 1, "failed"),
    ],
)
def test_the_run_state_follows_how_many_organizations_failed(
    tried: int, failed: int, state: str
) -> None:
    assert run_state(tried=tried, failed=failed) == state


async def test_one_organization_failing_does_not_stop_the_others() -> None:
    seen: list[UUID] = []

    async def work(tenant_id: UUID) -> int:
        seen.append(tenant_id)
        if tenant_id == B:
            raise ConnectionError("patient Jane Doe, 1 Main St")
        return 2

    with capture_logs() as logs:
        outcome = await each_tenant([A, B, C], work, event="test.pass_failed", job="x")

    assert seen == [A, B, C]
    assert (outcome.tried, outcome.done, outcome.failed, outcome.handled) == (3, 2, 1, 4)
    assert outcome.state == "partial"
    assert outcome.failures == [OrganizationFailure(B, "ConnectionError")]
    assert [(entry["event"], entry["tenant_id"], entry["job"]) for entry in logs] == [
        ("test.pass_failed", str(B), "x")
    ]


async def test_the_summary_keeps_the_error_types_and_never_the_message() -> None:
    async def work(tenant_id: UUID) -> int:
        if tenant_id == A:
            raise ValueError("secret detail")
        try:
            raise OSError("secret host")
        except OSError as error:
            raise LookupError("secret lookup") from error

    outcome = await each_tenant([A, B], work, event="test.pass_failed")
    summary = outcome.summary()
    assert summary == {
        "tried": 2,
        "done": 0,
        "failed": 2,
        "failures": [
            {"tenant_id": str(A), "error_type": "ValueError"},
            {"tenant_id": str(B), "error_type": "LookupError", "error_cause": "OSError"},
        ],
    }
    assert "secret" not in repr(summary)
    assert outcome.state == "failed"


async def test_work_that_returns_nothing_counts_as_done() -> None:
    async def work(tenant_id: UUID) -> None:
        return None

    outcome = await each_tenant([A, B], work, event="test.pass_failed")
    assert (outcome.tried, outcome.done, outcome.handled, outcome.state) == (
        2,
        2,
        0,
        "succeeded",
    )


async def test_an_organization_whose_items_failed_counts_as_failed_with_what_it_did() -> None:
    async def work(tenant_id: UUID) -> int:
        if tenant_id == B:
            try:
                raise ConnectionError("patient Jane Doe")
            except ConnectionError as error:
                raise ItemsFailed(handled=3, failed=1) from error
        return 2

    with capture_logs() as logs:
        outcome = await each_tenant([A, B], work, event="test.pass_failed")
    assert (outcome.tried, outcome.done, outcome.failed, outcome.handled) == (2, 1, 1, 5)
    assert outcome.state == "partial"
    assert outcome.summary()["failures"] == [
        {"tenant_id": str(B), "error_type": "ItemsFailed", "error_cause": "ConnectionError"}
    ]
    assert [(entry["event"], entry["items_failed"]) for entry in logs] == [("test.pass_failed", 1)]
    assert "Jane" not in repr(outcome.summary())


def test_an_empty_pass_succeeds() -> None:
    assert TenantPass().state == "succeeded"
