"""C0905: a readiness issue names its source and is advice, not a blocker. Invented data."""

from uuid import uuid4

from connect.modules.billing.domain.contracts import ReadinessIssue


def test_a_readiness_issue_names_its_source_and_is_advice() -> None:
    contract = uuid4()
    issue = ReadinessIssue("expired_contract", "P1", "Payer", "ended", contract_id=contract)
    assert issue.source_ref == f"billing_contract:{contract}"
    assert issue.blocker is False
    coded = ReadinessIssue("unmapped_code", "P1", "Payer", "no price", code="E0601")
    assert coded.source_ref == "payer:P1/code:E0601"
    assert ReadinessIssue("missing_contract", "P2", "Payer", "none").source_ref == "payer:P2"
