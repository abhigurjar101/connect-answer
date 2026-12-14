"""The browser worker and `BonafideBrowser`, against the local fake Bonafide on 127.0.0.1.

No real site is opened. The tests that drive Chrome are skipped when the installed Chrome
cannot start here. Synthetic data only.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from structlog.testing import capture_logs

from connect.composition.intake.wiring import build_dme
from connect.integrations.browser.runner import BrowserOptions, BrowserRunner
from connect.integrations.browser.script import (
    Inputs,
    PageMap,
    Script,
    ScriptError,
    Step,
    check,
)
from connect.integrations.dme import bonafide_pages as pages
from connect.integrations.dme.bonafide import BonafideBrowser, from_screen_date, to_screen_date
from connect.integrations.dme.fake_bonafide import FakeBonafide, chrome_can_start
from connect.integrations.dme.logins import PortalLogin, SecretStoreLogins
from connect.integrations.ports import (
    DmeDocument,
    DmeOrder,
    DmeOrderLine,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
)
from connect.modules.intake.infrastructure.simulators import SimulatedDme
from connect.platform.config.settings import Settings
from connect.platform.secrets.store import MemorySecretStore

TENANT = UUID("00000000-0000-0000-0000-00000000b0af")
OTHER = UUID("00000000-0000-0000-0000-00000000b0b0")
SECRET = "JBSWY3DPEHPK3PXP"  # A test secret, not anyone's.
PASSWORD = "test-password-1"
KEY = "case-1:handover:0"

ORDER = DmeOrder(
    first_name="Quill",
    last_name="Testerly",
    birth_date="1961-04-09",
    member_id="ZZT900111",
    payer_id="SHP01",
    physician_npi="1444444440",
    lines=(
        DmeOrderLine("E0601", 1, ("G47.33",)),
        DmeOrderLine("A7030", 2, ("G47.33", "J45.909")),
    ),
    authorization_number="AUTH-TEST-1",
    same_or_similar="None found.",
    documents=(
        DmeDocument(
            "ORD-1-prescription-1.pdf", "application/pdf", b"%PDF-1.4 test", "Prescription"
        ),
    ),
)

needs_chrome = pytest.mark.skipif(
    not chrome_can_start(), reason="the installed Chrome cannot start here"
)


@pytest.fixture
def fake() -> Iterator[FakeBonafide]:
    with FakeBonafide() as site:
        site.users["worker"] = (PASSWORD, SECRET)
        yield site


def _browser(
    site: FakeBonafide,
    *,
    login: PortalLogin | None = None,
    step_s: float = 5.0,
    total_s: float = 60.0,
) -> BonafideBrowser:
    store = MemorySecretStore()
    logins = SecretStoreLogins(store, "bonafide")
    logins.put(TENANT, login or PortalLogin("worker", PASSWORD, SECRET))
    return BonafideBrowser(
        base_url=site.url,
        logins=logins,
        step_timeout_s=step_s,
        total_timeout_s=total_s,
        look_s=0.5,
    )


# ---- without a browser -----------------------------------------------------------


def test_a_missing_input_is_an_error_before_the_browser_opens() -> None:
    script = Script("s", (Step("fill", "type name", "name", "{order.last_name}"),))
    with pytest.raises(ScriptError, match=r"order.last_name"):
        check(script, PageMap({"name": "#name"}), Inputs({}))
    with pytest.raises(ScriptError, match="no key 'missing'"):
        check(Script("s", (Step("click", "go", "missing"),)), PageMap({}), Inputs({}))


def test_every_bonafide_step_names_a_key_in_the_page_map() -> None:
    for script in pages.ALL_SCRIPTS:
        for step in script.steps:
            if step.target:
                assert step.target in pages.PAGES.selectors, (script.name, step.name)
    assert pages.PLACEHOLDER is True


def test_dates_are_typed_as_bonafide_shows_them_and_read_back() -> None:
    assert to_screen_date("1961-04-09") == "04/09/1961"
    assert from_screen_date("04/09/1961") == "1961-04-09"
    assert to_screen_date("not a date") == "not a date"


def test_a_runner_only_starts_for_its_own_host() -> None:
    with pytest.raises(ScriptError):
        BrowserRunner(
            BrowserOptions(base_url="https://elsewhere.test/", allowed_hosts=frozenset({"a.test"})),
            PageMap({}),
        )


def test_no_login_is_not_connected_and_opens_no_browser() -> None:
    browser = BonafideBrowser(
        base_url="https://bonafide.invalid/", logins=SecretStoreLogins(MemorySecretStore(), "b")
    )
    with pytest.raises(NotConnected):
        browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=OTHER)
    with pytest.raises(NotConnected):
        browser.read_order("O-1", tenant_id=None)


def test_a_login_is_kept_in_the_secret_store_per_client() -> None:
    store = MemorySecretStore()
    logins = SecretStoreLogins(store, "bonafide")
    logins.put(TENANT, PortalLogin("worker", PASSWORD, SECRET))
    assert list(store.values) == [f"tenants/{TENANT}/intake/bonafide/login"]
    assert logins.get(TENANT) == PortalLogin("worker", PASSWORD, SECRET)
    assert logins.get(OTHER) is None
    assert PASSWORD not in repr(logins.get(TENANT))


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_the_host_wires_bonafide_only_when_switched_on_and_set(tmp_path: Path) -> None:
    store = str(tmp_path / "secrets.json")
    on = _settings(
        env="dev",
        local_secret_store_path=store,
        intake_bonafide_enabled=True,
        intake_bonafide_base_url="https://bonafide.invalid/",
    )
    built = build_dme(on)
    assert isinstance(built, BonafideBrowser)
    assert built.order_url("O-7") == "https://bonafide.invalid/orders/O-7"
    # Switched on without an address, or off: the simulator locally, nothing elsewhere.
    no_address = _settings(env="dev", intake_bonafide_enabled=True)
    assert build_dme(no_address) is None
    assert isinstance(build_dme(_settings(env="local")), SimulatedDme)
    assert build_dme(_settings(env="dev")) is None


# ---- against the fake, in Chrome ---------------------------------------------------


@needs_chrome
def test_an_order_is_entered_and_read_back_the_same(fake: FakeBonafide) -> None:
    browser = _browser(fake)
    external = browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    saved = fake.orders[external]
    assert saved.notes == KEY
    assert [line.hcpcs for line in saved.lines] == ["E0601", "A7030"]
    assert saved.documents == [("ORD-1-prescription-1.pdf", "Prescription", 13)]
    patient = fake.patients[saved.patient_id]
    assert (patient.last_name, patient.birth_date) == ("Testerly", "04/09/1961")

    assert browser.read_order(external, tenant_id=TENANT) == ORDER
    entry = browser.entry(KEY)
    assert entry is not None
    assert (entry.external_id, entry.patient, entry.documents_attached) == (external, "created", 1)
    assert entry.url == f"{fake.url}orders/{external}"
    assert entry.screenshots and entry.screenshots[0].startswith(b"\x89PNG")


@needs_chrome
def test_an_existing_patient_is_found_not_made_again(fake: FakeBonafide) -> None:
    fake.add_patient(
        first_name="Quill",
        last_name="Testerly",
        birth_date="04/09/1961",
        member_id="ZZT900111",
        payer="SHP01",
    )
    browser = _browser(fake)
    external = browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    assert len(fake.patients) == 1
    assert fake.orders[external].patient_id == "P101"
    entry = browser.entry(KEY)
    assert entry is not None and entry.patient == "found"


@needs_chrome
def test_a_patient_matching_only_in_part_stops_for_a_person(fake: FakeBonafide) -> None:
    fake.add_patient(
        first_name="Quill",
        last_name="Testerly",
        birth_date="04/09/1961",
        member_id="OTHER0001",
        payer="SHP01",
    )
    with pytest.raises(OutsideSystemError, match="matches only in part"):
        _browser(fake).enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    assert fake.orders == {} and len(fake.patients) == 1


@needs_chrome
def test_the_same_key_twice_returns_the_same_order_and_makes_nothing(fake: FakeBonafide) -> None:
    browser = _browser(fake)
    first = browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    again = browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    assert again == first
    assert len(fake.orders) == 1 and len(fake.patients) == 1
    entry = browser.entry(KEY)
    assert entry is not None and entry.already_entered


@needs_chrome
def test_an_unknown_result_is_no_answer_and_the_next_try_finds_the_order(
    fake: FakeBonafide,
) -> None:
    fake.modes.add("cut_save")
    browser = _browser(fake, step_s=3.0)
    with pytest.raises(NoAnswer, match="unknown"):
        browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    assert len(fake.orders) == 1  # It was saved; the answer was lost.
    failed = browser.entry(KEY)
    assert failed is not None and failed.problem and failed.screenshots
    found = browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    assert found in fake.orders and len(fake.orders) == 1


@needs_chrome
def test_a_wrong_password_is_not_connected(fake: FakeBonafide) -> None:
    browser = _browser(fake, login=PortalLogin("worker", "wrong-password", SECRET))
    with pytest.raises(NotConnected, match="sign-in to Bonafide was refused"):
        browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    assert fake.orders == {}


@needs_chrome
def test_a_wrong_sign_in_code_secret_is_not_connected(fake: FakeBonafide) -> None:
    browser = _browser(fake, login=PortalLogin("worker", PASSWORD, "GEZDGNBVGY3TQOJQ"))
    with pytest.raises(NotConnected):
        browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)


@needs_chrome
def test_a_changed_screen_names_the_key_not_the_page(fake: FakeBonafide) -> None:
    fake.modes.add("renamed_npi")
    with pytest.raises(OutsideSystemError) as raised:
        _browser(fake, step_s=2.0).enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    assert type(raised.value) is OutsideSystemError
    words = str(raised.value)
    assert "'order_form.physician_npi'" in words and "screen has changed" in words
    assert "Testerly" not in words and "1444444440" not in words
    assert fake.orders == {}


@needs_chrome
def test_a_slow_page_before_any_save_is_a_plain_failure(fake: FakeBonafide) -> None:
    fake.modes.add("slow:/orders/search")
    fake.slow_seconds = 5.0
    with pytest.raises(OutsideSystemError) as raised:
        _browser(fake, step_s=1.5).enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
    assert type(raised.value) is OutsideSystemError
    assert "timed out" in str(raised.value)
    assert fake.orders == {}


@needs_chrome
def test_the_total_time_limit_stops_the_run(fake: FakeBonafide) -> None:
    fake.modes.add("slow:/patients/search")
    fake.slow_seconds = 15.0
    with pytest.raises(OutsideSystemError) as raised:
        _browser(fake, step_s=20.0, total_s=6.0).enter_order(
            ORDER, idempotency_key=KEY, tenant_id=TENANT
        )
    assert type(raised.value) is OutsideSystemError
    assert fake.orders == {} and fake.patients == {}


@needs_chrome
def test_pages_outside_the_allowed_host_are_refused(fake: FakeBonafide) -> None:
    runner = BrowserRunner(
        BrowserOptions(
            base_url=fake.url,
            allowed_hosts=frozenset({"127.0.0.1"}),
            step_timeout_s=3.0,
            system="Bonafide",
        ),
        PageMap({"away": "#away", "home": "#signed-in"}),
    )
    with runner.session() as session:
        direct = session.run(
            Script("s", (Step("goto", "open away", value="https://example.invalid/x"),)), Inputs()
        )
        assert direct.outcome == "failed" and "outside Bonafide" in direct.problem
        assert session.refused == ["example.invalid"]
    with runner.session() as session:
        linked = session.run(
            Script(
                "s",
                (
                    Step("goto", "open page", value="/elsewhere"),
                    Step("click", "follow link", "away"),
                    Step("wait_for", "wait", "home", timeout_s=1.0),
                ),
            ),
            Inputs(),
        )
        assert linked.outcome == "failed"
        assert "example.invalid" in session.refused
        with pytest.raises(OutsideSystemError, match="outside Bonafide"):
            linked.check()


@needs_chrome
def test_no_patient_detail_reaches_the_logs(
    fake: FakeBonafide, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    browser = _browser(fake)
    with capture_logs() as captured:
        external = browser.enter_order(ORDER, idempotency_key=KEY, tenant_id=TENANT)
        browser.read_order(external, tenant_id=TENANT)
        fake.modes.add("renamed_npi")
        with pytest.raises(OutsideSystemError):
            _browser(fake, step_s=2.0).enter_order(
                ORDER, idempotency_key="case-2:handover:0", tenant_id=TENANT
            )
    logged = " ".join(str(event) for event in captured) + " " + caplog.text
    assert captured, "the worker logs its steps"
    assert any(event.get("key") == "order_form.physician_npi" for event in captured)
    for secret in ("Quill", "Testerly", "1961", "04/09", "ZZT900111", PASSWORD, "AUTH-TEST-1"):
        assert secret not in logged, secret
