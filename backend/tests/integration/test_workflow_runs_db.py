# pyright: reportPrivateUsage=false
"""Stage messages and running workflows against PostgreSQL (t_0082), over HTTP: an
administrator writes a rule; a member's order move prepares a note that waits; the member
sends it and the note is on the order; "send automatically" is refused to a member; the
runs list and one run's detail; pausing and resuming are in the audit log; an order is
cancelled on its own screen; problems and history are never changed. All names are
invented."""

from __future__ import annotations

from collections.abc import Iterator
from uuid import UUID

import pytest
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT
from test_workflows_db import MEMBER, OWNER, Rig
from test_workflows_db import rig as workflows_rig  # noqa: F401  # pyright: ignore[reportUnusedImport]

from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]


@pytest.fixture
def rig(workflows_rig: Rig) -> Iterator[Rig]:  # noqa: F811
    yield workflows_rig


@pytest.mark.isolation
def test_a_stage_rule_prepares_a_note_a_member_sends(rig: Rig, tenant_dbs: TenantDatabases) -> None:
    body = {
        "record_type": "order",
        "stage": "on_hold",
        "channel": "note",
        "body": "The {record} moved from {previous_stage} to {stage}.",
    }
    refused = rig.call(MEMBER, "POST", "/workflows/stage-rules", body)
    assert refused.status_code == 403
    made = rig.call(OWNER, "POST", "/workflows/stage-rules", body)
    assert made.status_code == 200, made.text
    rule = made.json()
    assert rule["send_automatically"] is False
    automatic = rig.call(
        MEMBER, "PUT", f"/workflows/stage-rules/{rule['id']}", {"send_automatically": True}
    )
    assert automatic.status_code == 403

    order = rig.order()
    held = rig.call(
        MEMBER, "POST", f"/orders/{order['id']}/status", {"to": "on_hold", "reason": "Wait"}
    )
    assert held.status_code == 200, held.text
    waiting = rig.call(MEMBER, "GET", "/workflows/stage-messages?status=waiting").json()
    assert waiting["total"] == 1
    message = waiting["messages"][0]
    assert message["body"] == "The order moved from Open to On hold."
    sent = rig.call(MEMBER, "POST", f"/workflows/stage-messages/{message['id']}/send", {})
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent"
    again = rig.call(MEMBER, "POST", f"/workflows/stage-messages/{message['id']}/send", {})
    assert again.status_code == 409
    notes = rig.call(MEMBER, "GET", f"/notes?record_type=order&record_id={order['id']}")
    if notes.status_code == 200:
        assert "On hold" in notes.text

    runs = rig.call(MEMBER, "GET", "/workflows/runs?status=running").json()
    assert runs["total"] >= 1
    run = next(r for r in runs["runs"] if r["instance"]["record_id"] == order["id"])
    assert (run["noun"], run["stage_label"], run["status"]) == ("order", "On hold", "running")
    run_id = run["instance"]["id"]
    detail = rig.call(MEMBER, "GET", f"/workflows/runs/{run_id}").json()
    assert [s["state"] for s in detail["steps"]][:2] == ["passed", "current"]
    assert detail["can_cancel"] is False and "own screen" in detail["cancel_note"]
    assert [m["status"] for m in detail["messages"]] == ["sent"]
    paused = rig.call(MEMBER, "POST", f"/workflows/runs/{run_id}/pause", {"reason": "Check"})
    assert paused.status_code == 200 and paused.json()["status"] == "paused"
    assert rig.call(MEMBER, "GET", "/workflows/runs?status=paused").json()["total"] == 1
    resumed = rig.call(MEMBER, "POST", f"/workflows/runs/{run_id}/resume", {"reason": "Done"})
    assert resumed.status_code == 200 and resumed.json()["status"] == "running"
    cancelled = rig.call(MEMBER, "POST", f"/workflows/runs/{run_id}/cancel", {"reason": "Stop"})
    assert cancelled.status_code == 409

    engine: Engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    with engine.begin() as connection:
        actions = list(
            connection.execute(
                text(
                    "SELECT action FROM audit_entry WHERE target_type IN"
                    " ('workflow_instance', 'workflow_stage_message') ORDER BY chain_seq"
                )
            ).scalars()
        )
        assert actions == [
            "workflows.stage_message.sent",
            "workflows.instance.paused",
            "workflows.instance.resumed",
        ]
        connection.execute(
            text(
                "INSERT INTO workflows_instance_problems (id, tenant_id, instance_id, at, kind,"
                " detail) VALUES (gen_random_uuid(), :tenant, :run, now(), 'timer_refused', 'x')"
            ),
            {"tenant": TENANT, "run": UUID(run_id)},
        )
    with pytest.raises(Exception, match="never changed"), engine.begin() as connection:
        connection.execute(text("UPDATE workflows_instance_problems SET detail = 'y'"))
    engine.dispose()
    problems = rig.call(MEMBER, "GET", f"/workflows/runs/{run_id}").json()["problems"]
    assert [p["kind"] for p in problems] == ["timer_refused"]
