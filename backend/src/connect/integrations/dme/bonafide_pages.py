"""Bonafide's screens, as data: the page map, the addresses and the scripts.

PLACEHOLDER SELECTORS: to be recorded against the real Bonafide screens with the client's
login. Nobody on the team has seen Bonafide's screens yet. Every selector and address
below is a guess shaped by what a DME order entry needs, and matches only the local fake
used in tests (`fake_bonafide.py` beside this file). Before going live, a person signs in
with the client's login, records each screen, and replaces the values here. The code in
`bonafide.py` does not change when they do; only this file does.

Rules for whoever records them:
- One key per thing on a screen. Keep the key names; change only the selectors.
- A selector may use `{line.index}` (a row number) and nothing else: patient values are
  typed into fields, never put in a selector or an address.
- A search first waits for its results area (shown with or without hits), and only then
  looks for a first hit briefly. A slow page must never read as "not found": that would
  make a second order or patient.
- `ASSET_HOSTS` lists any other host Bonafide's pages load files from (a CDN). Pages are
  only ever opened on the configured Bonafide address.
"""

from __future__ import annotations

from connect.integrations.browser.script import PageMap, Script, Step

PLACEHOLDER = True
"""True until the selectors are recorded against the real screens."""

# How Bonafide shows a date. Our orders hold dates as YYYY-MM-DD.
SCREEN_DATE = "%m/%d/%Y"

# Hosts other than the Bonafide address that its pages may load files from.
ASSET_HOSTS: frozenset[str] = frozenset()

# Addresses, joined to the configured base address.
LOGIN_PATH = "/login"
ORDER_SEARCH_PATH = "/orders/search"
PATIENT_SEARCH_PATH = "/patients/search"
NEW_PATIENT_PATH = "/patients/new"
NEW_ORDER_PATH = "/patients/{patient.id}/orders/new"
ORDER_PATH = "/orders/{order.id}"
"""The order's own page. Also the link shown on the case page."""

PAGES = PageMap(
    {
        # Sign-in.
        "login.username": "#username",
        "login.password": "#password",
        "login.submit": "#sign-in",
        "login.code": "#code",
        "login.code_submit": "#verify",
        "login.done": "#signed-in",
        # Find an order by our reference (the idempotency key in the order's notes).
        "order_search.reference": "#order-reference-search",
        "order_search.submit": "#order-search",
        "order_search.results": "#order-results",
        "order_search.first_result_id": "#order-results tr.result:first-child .order-id",
        # Find a patient.
        "patient_search.last_name": "#patient-last-name-search",
        "patient_search.birth_date": "#patient-dob-search",
        "patient_search.member_id": "#patient-member-search",
        "patient_search.submit": "#patient-search",
        "patient_search.results": "#patient-results",
        "patient_search.first_result_id": "#patient-results tr.result:first-child .patient-id",
        "patient_search.first_result_birth_date": (
            "#patient-results tr.result:first-child .patient-dob"
        ),
        "patient_search.first_result_member_id": (
            "#patient-results tr.result:first-child .patient-member"
        ),
        # The new patient form.
        "patient_form.first_name": "#patient-first-name",
        "patient_form.last_name": "#patient-last-name",
        "patient_form.birth_date": "#patient-dob",
        "patient_form.member_id": "#patient-member",
        "patient_form.payer": "#patient-payer",
        "patient_form.save": "#patient-save",
        "patient_form.saved_id": "#patient-saved .patient-id",
        # The new order form.
        "order_form.payer": "#order-payer",
        "order_form.physician_npi": "#order-npi",
        "order_form.authorization_number": "#order-auth",
        "order_form.same_or_similar": "#order-sns",
        "order_form.reference": "#order-notes",
        "order_form.add_line": "#add-line",
        "order_form.save": "#order-save",
        # One order line; `{line.index}` is the row number from 1.
        "order_line.hcpcs": "#line-{line.index} .line-hcpcs",
        "order_line.units": "#line-{line.index} .line-units",
        "order_line.diagnoses": "#line-{line.index} .line-dx",
        # Attach a document to the order being made.
        "attach.file": "#attach-file",
        "attach.kind": "#attach-kind",
        "attach.count": "#attached-count",
        # The order's own page.
        "order_summary.id": "#order-id",
        "order_summary.first_name": "#summary-first-name",
        "order_summary.last_name": "#summary-last-name",
        "order_summary.birth_date": "#summary-dob",
        "order_summary.member_id": "#summary-member",
        "order_summary.payer": "#summary-payer",
        "order_summary.physician_npi": "#summary-npi",
        "order_summary.authorization_number": "#summary-auth",
        "order_summary.same_or_similar": "#summary-sns",
        "order_summary.line_count": "#summary-lines",
        "order_summary.line_hcpcs": "#summary-line-{line.index} .line-hcpcs",
        "order_summary.line_units": "#summary-line-{line.index} .line-units",
        "order_summary.line_diagnoses": "#summary-line-{line.index} .line-dx",
    }
)

# A short wait where a missing element is an answer ("no such order"), not a failure.
LOOK_S = 4.0
# How long the page may take to show that the sign-in went through.
SIGN_IN_S = 15.0

LOGIN = Script(
    "login",
    (
        Step("goto", "open sign-in", value=LOGIN_PATH),
        Step("fill", "type user name", "login.username", "{login.username}"),
        Step("fill", "type password", "login.password", "{login.password}"),
        Step("click", "sign in", "login.submit"),
    ),
)

LOGIN_CODE = Script(
    "login_code",
    (
        Step("totp", "type sign-in code", "login.code", "{login.totp_secret}", denies_login=True),
        Step("click", "verify code", "login.code_submit", denies_login=True),
    ),
)

SIGNED_IN = Script(
    "signed_in",
    (Step("wait_for", "check signed in", "login.done", denies_login=True, timeout_s=SIGN_IN_S),),
)

FIND_ORDER = Script(
    "find_order",
    (
        Step("goto", "open order search", value=ORDER_SEARCH_PATH),
        Step("fill", "type reference", "order_search.reference", "{reference}"),
        Step("click", "search orders", "order_search.submit"),
        Step("wait_for", "wait for order results", "order_search.results"),
        Step(
            "read",
            "read found order",
            "order_search.first_result_id",
            into="found_order_id",
            optional=True,
            timeout_s=LOOK_S,
        ),
    ),
)

FIND_PATIENT = Script(
    "find_patient",
    (
        Step("goto", "open patient search", value=PATIENT_SEARCH_PATH),
        Step("fill", "type last name", "patient_search.last_name", "{order.last_name}"),
        Step("fill", "type birth date", "patient_search.birth_date", "{order.birth_date}"),
        Step("fill", "type member id", "patient_search.member_id", "{order.member_id}"),
        Step("click", "search patients", "patient_search.submit"),
        Step("wait_for", "wait for patient results", "patient_search.results"),
        Step(
            "read",
            "read found patient",
            "patient_search.first_result_id",
            into="patient_id",
            optional=True,
            timeout_s=LOOK_S,
        ),
        Step(
            "read",
            "read found birth date",
            "patient_search.first_result_birth_date",
            into="patient_birth_date",
            optional=True,
            timeout_s=LOOK_S,
        ),
        Step(
            "read",
            "read found member id",
            "patient_search.first_result_member_id",
            into="patient_member_id",
            optional=True,
            timeout_s=LOOK_S,
        ),
    ),
)

CREATE_PATIENT = Script(
    "create_patient",
    (
        Step("goto", "open new patient", value=NEW_PATIENT_PATH),
        Step("fill", "type first name", "patient_form.first_name", "{order.first_name}"),
        Step("fill", "type last name", "patient_form.last_name", "{order.last_name}"),
        Step("fill", "type birth date", "patient_form.birth_date", "{order.birth_date}"),
        Step("fill", "type member id", "patient_form.member_id", "{order.member_id}"),
        Step("fill", "type payer", "patient_form.payer", "{order.payer_id}"),
        Step("click", "save patient", "patient_form.save", writes=True),
        Step("read", "read new patient", "patient_form.saved_id", into="patient_id"),
    ),
)

START_ORDER = Script(
    "start_order",
    (
        Step("goto", "open new order", value=NEW_ORDER_PATH),
        Step("fill", "type payer", "order_form.payer", "{order.payer_id}"),
        Step("fill", "type ordering doctor", "order_form.physician_npi", "{order.physician_npi}"),
        Step(
            "fill",
            "type authorization",
            "order_form.authorization_number",
            "{order.authorization_number}",
        ),
        Step(
            "fill", "type same or similar", "order_form.same_or_similar", "{order.same_or_similar}"
        ),
        Step("fill", "type reference", "order_form.reference", "{reference}"),
    ),
)

ADD_LINE = Script(
    "add_line",
    (
        Step("click", "add line", "order_form.add_line"),
        Step("fill", "type code", "order_line.hcpcs", "{line.hcpcs}"),
        Step("fill", "type units", "order_line.units", "{line.units}"),
        Step("fill", "type diagnoses", "order_line.diagnoses", "{line.diagnoses}"),
    ),
)

ATTACH = Script(
    "attach",
    (
        Step("fill", "type document kind", "attach.kind", "{document.kind}"),
        Step("upload", "attach document", "attach.file", file="document"),
        Step("assert_text", "check attached", "attach.count", "{document.count}"),
    ),
)

SAVE_ORDER = Script(
    "save_order",
    (
        Step("click", "save order", "order_form.save", writes=True),
        Step("read", "read new order", "order_summary.id", into="order_id"),
        Step("screenshot", "saved order"),
    ),
)

READ_ORDER = Script(
    "read_order",
    (
        Step("goto", "open order", value=ORDER_PATH),
        Step("read", "read order id", "order_summary.id", into="order_id"),
        Step("read", "read first name", "order_summary.first_name", into="first_name"),
        Step("read", "read last name", "order_summary.last_name", into="last_name"),
        Step("read", "read birth date", "order_summary.birth_date", into="birth_date"),
        Step("read", "read member id", "order_summary.member_id", into="member_id"),
        Step("read", "read payer", "order_summary.payer", into="payer_id"),
        Step("read", "read ordering doctor", "order_summary.physician_npi", into="physician_npi"),
        Step(
            "read",
            "read authorization",
            "order_summary.authorization_number",
            into="authorization_number",
        ),
        Step(
            "read", "read same or similar", "order_summary.same_or_similar", into="same_or_similar"
        ),
        Step("read", "read line count", "order_summary.line_count", into="line_count"),
    ),
)

READ_LINE = Script(
    "read_line",
    (
        Step("read", "read code", "order_summary.line_hcpcs", into="hcpcs"),
        Step("read", "read units", "order_summary.line_units", into="units"),
        Step("read", "read diagnoses", "order_summary.line_diagnoses", into="diagnoses"),
    ),
)

ALL_SCRIPTS = (
    LOGIN,
    LOGIN_CODE,
    SIGNED_IN,
    FIND_ORDER,
    FIND_PATIENT,
    CREATE_PATIENT,
    START_ORDER,
    ADD_LINE,
    ATTACH,
    SAVE_ORDER,
    READ_ORDER,
    READ_LINE,
)
