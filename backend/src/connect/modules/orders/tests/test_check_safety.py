"""The two approved safety changes in how an order's checks are chosen (`choose`): today's
behavior with both switches off, a payer's checks added to the type's with the overrides
kept, and mandatory checks locked on completion. Synthetic values only."""

from connect.modules.orders.domain.checks import (
    BY_KEY,
    EVERY_TYPE_SOURCE,
    LOCK_SOURCE,
    PAYER_SOURCE,
    TODAY,
    TYPE_SOURCE,
    CheckSetting,
    Choice,
    Chosen,
    Override,
    SafetySwitches,
    choose,
)

TYPE = (
    CheckSetting("items_present", "error"),
    CheckSetting("policy_present", "error"),
    CheckSetting("delivery_scheduled", "warning"),
)
PAYER = (
    CheckSetting("policy_present", "warning"),
    CheckSetting("prescriber_pecos", "error"),
)
ON = SafetySwitches(mandatory_lock=True, payer_adds=True)


def _by_key(choice: Choice) -> dict[str, Chosen]:
    return {c.setting.key: c for c in choice.chosen}


def test_authorization_is_the_mandatory_order_check() -> None:
    assert {k for k, c in BY_KEY.items() if c.mandatory} == {"authorization_present"}


def test_today_a_payer_list_replaces_the_type_list() -> None:
    choice = choose(TYPE, TYPE_SOURCE, PAYER, "done", TODAY)
    assert choice.settings == PAYER
    assert {c.setting.key for c in choice.dropped} == {"items_present", "delivery_scheduled"}
    # The override of a check both name is still shown.
    policy = _by_key(choice)["policy_present"]
    assert policy.overrode == (Override(TYPE_SOURCE, "error"),)


def test_today_without_a_payer_list_the_type_list_applies() -> None:
    choice = choose(TYPE, EVERY_TYPE_SOURCE, None, "done", TODAY)
    assert choice.settings == TYPE and not choice.dropped
    assert all(c.source == EVERY_TYPE_SOURCE for c in choice.chosen)


def test_payer_checks_add_to_the_type_checks_and_win_where_both_name_one() -> None:
    choice = choose(TYPE, TYPE_SOURCE, PAYER, "open", SafetySwitches(payer_adds=True))
    found = _by_key(choice)
    assert set(found) == {
        "items_present",
        "policy_present",
        "delivery_scheduled",
        "prescriber_pecos",
    }
    assert not choice.dropped
    policy = found["policy_present"]
    assert policy.setting.severity == "warning"
    assert policy.source == PAYER_SOURCE
    assert policy.overrode == (Override(TYPE_SOURCE, "error"),)


def test_the_lock_adds_a_mandatory_check_as_an_error_on_completion() -> None:
    choice = choose(TYPE, TYPE_SOURCE, None, "done", SafetySwitches(mandatory_lock=True))
    auth = _by_key(choice)["authorization_present"]
    assert auth.setting.severity == "error" and auth.locked
    assert auth.source == LOCK_SOURCE


def test_the_lock_raises_a_mandatory_warning_and_beats_an_empty_payer_list() -> None:
    soft = (CheckSetting("authorization_present", "warning"),)
    raised = _by_key(choose(soft, TYPE_SOURCE, None, "done", ON))["authorization_present"]
    assert raised.setting.severity == "error"
    assert raised.overrode[-1] == Override(TYPE_SOURCE, "warning")
    # A payer that switches every check off for completion cannot switch the lock off.
    empty = choose(TYPE, TYPE_SOURCE, (), "done", SafetySwitches(mandatory_lock=True))
    assert [s.key for s in empty.settings] == ["authorization_present"]


def test_the_lock_applies_only_on_completion() -> None:
    choice = choose(TYPE, TYPE_SOURCE, None, "on_hold", ON)
    assert "authorization_present" not in _by_key(choice)


def test_studio_extras_add_or_raise_never_lower() -> None:
    extras = (
        CheckSetting("diagnoses_allowed", "warning"),
        CheckSetting("items_present", "warning"),
    )
    found = _by_key(choose(TYPE, TYPE_SOURCE, None, "open", TODAY, extras))
    assert found["diagnoses_allowed"].setting.severity == "warning"
    assert found["items_present"].setting.severity == "error"
