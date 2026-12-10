"""Bonafide behind the `DmeSystem` port, driven by the browser worker with each client's own
Bonafide login. Bonafide has no API we can use; an API connector can replace this later
behind the same port.

What Bonafide's screens look like is not known yet: the selectors, addresses and scripts are
in `bonafide_pages.py` and are placeholders until recorded against the real screens. This
file holds only what does not depend on them: the order of the work, the idempotency
search, the patient match and the read-back.

Entering an order:
1. Sign in (user name, password, and a sign-in code when the login has a code secret).
2. Look for an order already carrying our reference (the idempotency key, typed into the
   order's notes). Found: its id is returned and nothing new is made. This is what makes a
   retry after an unknown result safe.
3. Find the patient by last name, birth date and member id, or create them. A search hit
   whose birth date or member id differs stops for a person: no second patient is made.
4. Make the order with its lines and documents, save it, and read its id from the page.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
from urllib.parse import urljoin
from uuid import UUID

import structlog

from connect.integrations.browser.runner import (
    BrowserOptions,
    BrowserRunner,
    BrowserSession,
    host_of,
)
from connect.integrations.browser.script import (
    InputFile,
    Inputs,
    PageMap,
    Script,
    check_all,
    fill_in,
)
from connect.integrations.dme import bonafide_pages as pages
from connect.integrations.dme.logins import PortalLogin, SignInTry
from connect.integrations.ports import (
    DME_BASE_OPERATIONS,
    DmeEntry,
    DmeOperation,
    DmeOrder,
    DmeOrderLine,
    NotConnected,
    OutsideSystemError,
)

_log = structlog.get_logger()

SYSTEM = "Bonafide"
_KEEP_ENTRIES = 200

Logins = Callable[[UUID], PortalLogin | None]


def to_screen_date(iso: str) -> str:
    """YYYY-MM-DD as Bonafide shows a date. Anything else is typed as it is."""
    try:
        return datetime.strptime(iso.strip(), "%Y-%m-%d").strftime(pages.SCREEN_DATE)
    except ValueError:
        return iso


def from_screen_date(text: str) -> str:
    try:
        return datetime.strptime(text.strip(), pages.SCREEN_DATE).strftime("%Y-%m-%d")
    except ValueError:
        return text.strip()


def _same(a: str, b: str) -> bool:
    return a.strip().casefold() == b.strip().casefold()


class BonafideBrowser:
    """`DmeSystem` (and `DmeEntryReport`) for Bonafide. One browser session per call, with
    the client's own login: no cookies are shared between clients or calls."""

    def __init__(
        self,
        *,
        base_url: str,
        logins: Logins,
        step_timeout_s: float = 20.0,
        total_timeout_s: float = 180.0,
        headless: bool = True,
        look_s: float | None = None,
        page_map: PageMap = pages.PAGES,
        runner: BrowserRunner | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self._logins = logins
        self._runner = runner or BrowserRunner(
            BrowserOptions(
                base_url=self.base_url,
                allowed_hosts=frozenset({host_of(self.base_url)}),
                asset_hosts=pages.ASSET_HOSTS,
                step_timeout_s=step_timeout_s,
                total_timeout_s=total_timeout_s,
                headless=headless,
                system=SYSTEM,
                optional_timeout_s=look_s,
            ),
            page_map,
        )
        self._entries: OrderedDict[str, DmeEntry] = OrderedDict()
        self._lock = threading.Lock()

    # ---- the port ------------------------------------------------------------------

    system_name = "bonafide"

    def operations(self) -> frozenset[DmeOperation]:
        """Only the bundled order entry and its read-back (GF16). A patient, a file or a
        status on their own waits for Bonafide's screens to be recorded."""
        return DME_BASE_OPERATIONS

    def enter_order(
        self, order: DmeOrder, *, idempotency_key: str, tenant_id: UUID | None = None
    ) -> str:
        login = self._login(tenant_id)
        base = self._inputs(order, idempotency_key, login)
        lines = [self._line_inputs(base, index, line) for index, line in enumerate(order.lines, 1)]
        documents = [
            Inputs(
                {**base.values, "document.kind": doc.kind, "document.count": str(number)},
                {"document": InputFile(doc.name, doc.content_type, doc.data)},
            )
            for number, doc in enumerate(order.documents, 1)
        ]
        # Everything is checked before the browser opens: a missing input is our bug.
        check_all(
            [
                *self._sign_in_scripts(base, login),
                (pages.FIND_ORDER, base),
                (pages.FIND_PATIENT, base),
                (pages.CREATE_PATIENT, base),
                (pages.START_ORDER, base.with_values({"patient.id": "0"})),
                *((pages.ADD_LINE, line) for line in lines),
                *((pages.ATTACH, doc) for doc in documents),
                (pages.SAVE_ORDER, base),
            ],
            self._runner.page_map,
        )
        _log.info("bonafide.enter_order", lines=len(lines), documents=len(documents))
        with self._runner.session() as session:
            try:
                return self._enter(session, base, login, lines, documents, idempotency_key)
            except OutsideSystemError as error:
                self._keep(
                    idempotency_key,
                    DmeEntry(screenshots=self._pictures(session), problem=str(error)),
                )
                raise

    def read_order(self, external_id: str, *, tenant_id: UUID | None = None) -> DmeOrder:
        login = self._login(tenant_id)
        base = Inputs(
            {
                "login.username": login.username,
                "login.password": login.password,
                "login.totp_secret": login.totp_secret,
                "order.id": external_id,
            }
        )
        check_all(
            [*self._sign_in_scripts(base, login), (pages.READ_ORDER, base)], self._runner.page_map
        )
        _log.info("bonafide.read_order")
        with self._runner.session() as session:
            self._sign_in(session, base, login)
            read = session.run(pages.READ_ORDER, base).check().variables
            if read.get("order_id", "") != external_id:
                raise OutsideSystemError(
                    f"{SYSTEM} showed a different order than the one asked for."
                )
            try:
                count = int(read.get("line_count", "") or "0")
            except ValueError:
                raise OutsideSystemError(
                    f"{SYSTEM}: the order's line count could not be read."
                ) from None
            lines: list[DmeOrderLine] = []
            for index in range(1, count + 1):
                got = (
                    session.run(pages.READ_LINE, base.with_values({"line.index": str(index)}))
                    .check()
                    .variables
                )
                try:
                    units = int(got.get("units", ""))
                except ValueError:
                    raise OutsideSystemError(
                        f"{SYSTEM}: the units on line {index} could not be read."
                    ) from None
                lines.append(
                    DmeOrderLine(
                        hcpcs=got.get("hcpcs", ""),
                        units=units,
                        diagnoses=tuple(
                            part.strip()
                            for part in got.get("diagnoses", "").split(",")
                            if part.strip()
                        ),
                    )
                )
        return DmeOrder(
            first_name=read.get("first_name", ""),
            last_name=read.get("last_name", ""),
            birth_date=from_screen_date(read.get("birth_date", "")),
            member_id=read.get("member_id", ""),
            payer_id=read.get("payer_id", ""),
            physician_npi=read.get("physician_npi", ""),
            lines=tuple(lines),
            authorization_number=read.get("authorization_number", ""),
            same_or_similar=read.get("same_or_similar", ""),
        )

    def entry(self, idempotency_key: str) -> DmeEntry | None:
        with self._lock:
            return self._entries.get(idempotency_key)

    def order_url(self, external_id: str) -> str:
        return urljoin(self.base_url, fill_in(pages.ORDER_PATH, {"order.id": external_id}))

    # ---- the steps -----------------------------------------------------------------

    def _enter(
        self,
        session: BrowserSession,
        base: Inputs,
        login: PortalLogin,
        lines: list[Inputs],
        documents: list[Inputs],
        key: str,
    ) -> str:
        self._sign_in(session, base, login)
        found = session.run(pages.FIND_ORDER, base).check().variables.get("found_order_id", "")
        if found:
            _log.info("bonafide.order_already_there")
            self._keep(
                key,
                DmeEntry(
                    external_id=found,
                    already_entered=True,
                    url=self.order_url(found),
                    screenshots=self._pictures(session),
                ),
            )
            return found
        patient = session.run(pages.FIND_PATIENT, base).check().variables
        patient_id = patient.get("patient_id", "")
        how: str
        if patient_id:
            wanted = base.values
            if not (
                _same(patient.get("patient_birth_date", ""), wanted["order.birth_date"])
                and _same(patient.get("patient_member_id", ""), wanted["order.member_id"])
            ):
                raise OutsideSystemError(
                    f"{SYSTEM} has a patient that matches only in part. A person must choose "
                    "the patient there."
                )
            how = "found"
        else:
            created = session.run(pages.CREATE_PATIENT, base).check().variables
            patient_id = created.get("patient_id", "")
            if not patient_id:
                raise OutsideSystemError(f"{SYSTEM} did not show the new patient's id.")
            how = "created"
        with_patient = base.with_values({"patient.id": patient_id})
        session.run(pages.START_ORDER, with_patient).check()
        for line in lines:
            session.run(pages.ADD_LINE, line).check()
        for document in documents:
            session.run(pages.ATTACH, document).check()
        external = session.run(pages.SAVE_ORDER, base).check().variables.get("order_id", "")
        if not external:
            raise OutsideSystemError(f"{SYSTEM} did not show the new order's id.")
        self._keep(
            key,
            DmeEntry(
                external_id=external,
                patient="found" if how == "found" else "created",
                documents_attached=len(documents),
                patient_id=patient_id,
                url=self.order_url(external),
                screenshots=self._pictures(session),
            ),
        )
        _log.info("bonafide.order_entered", patient=how, documents=len(documents))
        return external

    def _sign_in_scripts(self, base: Inputs, login: PortalLogin) -> list[tuple[Script, Inputs]]:
        scripts = [(pages.LOGIN, base)]
        if login.totp_secret:
            scripts.append((pages.LOGIN_CODE, base))
        scripts.append((pages.SIGNED_IN, base))
        return scripts

    def try_sign_in(self, login: PortalLogin) -> SignInTry:
        """Sign in with this login and stop: nothing after the sign-in runs. For the
        client's "Test sign-in" on Connections → Logins."""
        base = Inputs(
            {
                "login.username": login.username,
                "login.password": login.password,
                "login.totp_secret": login.totp_secret,
            }
        )
        scripts = self._sign_in_scripts(base, login)
        check_all(scripts, self._runner.page_map)
        _log.info("bonafide.try_sign_in")
        code_done = False
        try:
            with self._runner.session() as session:
                for script, inputs in scripts:
                    result = session.run(script, inputs)
                    if result.outcome != "done":
                        kind = next(
                            (s.kind for s in script.steps if s.name == result.failed_step), ""
                        )
                        return SignInTry(
                            False,
                            failure=result.failure or "failed",
                            failed_kind=kind,
                            code_done=code_done,
                            problem=result.problem,
                            screenshots=self._pictures(session),
                        )
                    if script is pages.LOGIN_CODE:
                        code_done = True
                return SignInTry(True, screenshots=self._pictures(session))
        except OutsideSystemError as error:
            # The browser could not start: nothing was opened.
            return SignInTry(False, failure="failed", problem=str(error))

    def _sign_in(self, session: BrowserSession, base: Inputs, login: PortalLogin) -> None:
        for script, inputs in self._sign_in_scripts(base, login):
            session.run(script, inputs).check()

    # ---- inputs --------------------------------------------------------------------

    def _login(self, tenant_id: UUID | None) -> PortalLogin:
        if tenant_id is None:
            raise NotConnected(f"{SYSTEM} needs the client's own login, and no client was named.")
        login = self._logins(tenant_id)
        if login is None or not login.complete:
            raise NotConnected(
                f"{SYSTEM} is not connected for this client yet: no login is kept for the "
                "browser worker."
            )
        return login

    def _inputs(self, order: DmeOrder, key: str, login: PortalLogin) -> Inputs:
        return Inputs(
            {
                "login.username": login.username,
                "login.password": login.password,
                "login.totp_secret": login.totp_secret,
                "reference": key,
                "order.first_name": order.first_name,
                "order.last_name": order.last_name,
                "order.birth_date": to_screen_date(order.birth_date),
                "order.member_id": order.member_id,
                "order.payer_id": order.payer_id,
                "order.physician_npi": order.physician_npi,
                "order.authorization_number": order.authorization_number,
                "order.same_or_similar": order.same_or_similar,
            }
        )

    def _line_inputs(self, base: Inputs, index: int, line: DmeOrderLine) -> Inputs:
        return base.with_values(
            {
                "line.index": str(index),
                "line.hcpcs": line.hcpcs,
                "line.units": str(line.units),
                "line.diagnoses": ", ".join(line.diagnoses),
            }
        )

    # ---- what was done -------------------------------------------------------------

    def _pictures(self, session: BrowserSession) -> tuple[bytes, ...]:
        return tuple(shot.data for shot in session.screenshots)

    def _keep(self, key: str, entry: DmeEntry) -> None:
        with self._lock:
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > _KEEP_ENTRIES:
                self._entries.popitem(last=False)
