"""Integrations with no database: field maps and mapping, connection settings that refuse
secrets, the agreed identifiers and the tables of status moves. All names and numbers are
invented.

Parity list (from the notes on the existing product's partner feeds, as tests):

- A message is kept once per connection and its own id; receiving it twice changes
  nothing (database test).
- A person is matched by the partner's own id first, then only when every agreed
  identifier is the same; a near match or several go to a person, never a guess (database
  test).
- A connection's secret is never a setting: it is the name of a secret-store entry.
- A failed message is visible, with retry and reject (with a reason) per message.
- Outbound is driven by an event (an order's status change) and tried a bounded number of
  times, with the outside system's answer kept (database test).
- A mapping reads plain structured data only; HL7 is tested in `test_hl7.py`. The local
  fakes of an outside system are tested in `backend/tests/unit/test_partner_feed_fake.py`
  and `backend/tests/unit/test_hl7_transport.py`.
"""

from __future__ import annotations

import pytest

from connect.modules.integrations.domain.mapping import (
    MappedItem,
    MappingProblem,
    Rule,
    check_rules,
    map_payload,
)
from connect.modules.integrations.domain.records import (
    check_in_move,
    check_out_move,
    clean_match_on,
    clean_settings,
    clean_subscriptions,
)
from connect.platform.common.errors import ConflictError, ValidationError


def test_a_map_takes_only_known_fields_once() -> None:
    with pytest.raises(ValidationError, match="not a field"):
        check_rules([Rule("a", "contact.ssn")])
    with pytest.raises(ValidationError, match="filled twice"):
        check_rules([Rule("a", "contact.last_name"), Rule("b", "contact.last_name")])
    with pytest.raises(ValidationError, match="path"):
        check_rules([Rule("a..b", "contact.last_name")])
    with pytest.raises(ValidationError, match="no default"):
        check_rules([Rule("a", "contact.last_name", required=True, default="X")])
    with pytest.raises(ValidationError, match="takes no default"):
        check_rules([Rule("a", "contact.dob", default="2000-01-01")])
    with pytest.raises(ValidationError, match="at least one"):
        check_rules([])


def test_mapping_reads_paths_and_never_guesses() -> None:
    rules = check_rules(
        [
            Rule("p.name.last", "contact.last_name", required=True),
            Rule("p.birth", "contact.dob"),
            Rule("lines", "order.items"),
            Rule("kind", "document.kind", default="OT"),
        ]
    )
    mapped = map_payload(
        rules,
        {
            "p": {"name": {"last": "  Fixture  "}, "birth": "1961-02-03T00:00:00"},
            "lines": [{"code": "e 0601", "quantity": 2}],
        },
    )
    assert mapped.group("contact") == {"last_name": "Fixture", "dob": "1961-02-03"}
    assert mapped.group("order")["items"] == (MappedItem("E0601", 2),)
    assert not mapped.has("document")  # only a default: not in the message
    with pytest.raises(MappingProblem, match=r"no contact.last_name"):
        map_payload(rules, {"p": {"birth": "1961-02-03"}})
    with pytest.raises(MappingProblem, match="not a date"):
        map_payload(rules, {"p": {"name": {"last": "F"}, "birth": "03/02/1961"}})
    with pytest.raises(MappingProblem, match="whole quantity"):
        map_payload(rules, {"p": {"name": {"last": "F"}}, "lines": [{"code": "A", "quantity": 0}]})
    with pytest.raises(MappingProblem, match="not a plain value"):
        map_payload(rules, {"p": {"name": {"last": {"x": 1}}}})


def test_a_document_needs_its_reference() -> None:
    rules = check_rules([Rule("title", "document.title")])
    with pytest.raises(MappingProblem, match=r"document.reference"):
        map_payload(rules, {"title": "Referral"})


def test_settings_refuse_anything_like_a_secret() -> None:
    assert clean_settings({"folder": "in", "port": 22, "codes": ["A", "B"]})["port"] == 22
    for name in ("password", "api_key", "client_secret", "private_key", "token"):
        with pytest.raises(ValidationError, match="secret store"):
            clean_settings({name: "x"})
    with pytest.raises(ValidationError, match="plain values"):
        clean_settings({"nested": [{"a": 1}]})
    with pytest.raises(ValidationError):
        clean_settings({"Bad-Name": 1})


def test_a_person_is_matched_on_at_least_name_and_birth_date() -> None:
    assert clean_match_on(["first_name", "last_name", "dob", "zip"])[-1] == "zip"
    with pytest.raises(ValidationError, match="at least"):
        clean_match_on(["last_name", "dob"])
    with pytest.raises(ValidationError):
        clean_match_on(["first_name", "last_name", "dob", "ssn"])
    assert clean_subscriptions(["order.status", "order.status"]) == ("order.status",)
    with pytest.raises(ValidationError):
        clean_subscriptions(["everything"])


def test_status_moves_follow_the_tables() -> None:
    assert check_in_move("received", "mapped", "", origin="system") == ""
    with pytest.raises(ConflictError):
        check_in_move("applied", "received", "", origin="person")
    with pytest.raises(ValidationError, match="say why"):
        check_in_move("needs_person", "rejected", "", origin="person")
    assert check_in_move("rejected", "received", "again", origin="person") == "again"
    with pytest.raises(ConflictError):
        check_out_move("sent", "queued", "")
    assert check_out_move("failed", "queued", "") == ""
