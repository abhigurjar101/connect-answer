"""Matches and decisions on an order, before anything is written to the client's system.

`Matches` works out every decision (`domain/decisions.py`) and the branch an order is
billed under (`domain/branch_choice.py`). The engine uses it at Review: while a decision
needs a person, the order stops there and cannot be approved. `MatchDesk` is what people
use: the decisions list and its answers, the order's lines matched to the item catalogue,
and the client's document filing map.

Every answer is kept on the case as a mark (`branch:`, `referring:`, `pcp:`, `skip:`,
`chosen:`, `catalogue:`), with a line in the live activity (no patient detail) and an entry
in the organization's audit log naming who did it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.ports import (
    BillingBranch,
    BranchOffices,
    Catalogue,
    Directory,
    Payers,
    Store,
)
from connect.modules.intake.domain.branch_choice import (
    BranchOffice,
    BranchSuggestion,
    suggest_branch,
)
from connect.modules.intake.domain.case import Activity, Case
from connect.modules.intake.domain.catalogue import (
    NO_ITEM,
    CatalogueItem,
    LineMatch,
    clean_filing,
    match_lines,
    picks_of,
    with_pick,
)
from connect.modules.intake.domain.decisions import (
    BRANCH_MARK,
    CHOSEN,
    DECISION_KEYS,
    DECISION_LABEL,
    FIELDS,
    MARK_PREFIX,
    PEOPLE_KEYS,
    SKIPPED,
    Decision,
    DecisionKey,
    Decisions,
    DirectoryKey,
    directory_decision,
    marked_value,
    summary,
)
from connect.modules.intake.domain.directory import (
    Doctor,
    Facility,
    find_doctor,
    find_facility,
    npi_valid,
    split_name,
)
from connect.modules.intake.domain.fields import normalise
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.workflow import STAGES, Settings
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

DIRECTORY_CHECKED = "directory:checked"
"""The engine's mark: the doctor and facility were looked up (`engine.DIRECTORY_CHECKED`)."""

_BEFORE_READ = frozenset({"sort", "read"})


def _uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None


def _later(stage: str, than: str) -> bool:
    """Whether the case's stage is at or after another in the built-in order."""
    order = list(STAGES)
    if stage == "done":
        return True
    return stage in order and than in order and order.index(stage) >= order.index(than)


class Matches:
    def __init__(
        self,
        store: Store,
        *,
        directory: Directory,
        payers: Payers,
        billing: BillingBranch | None,
    ) -> None:
        self._store = store
        self._directory = directory
        self._payers = payers
        self._billing = billing

    # ---- the branch -----------------------------------------------------------------

    async def offices(self, tenant_id: UUID) -> tuple[BranchOffice, ...]:
        if not isinstance(self._billing, BranchOffices):
            return ()
        return tuple(await self._billing.offices(tenant_id))

    async def branch(
        self, case: Case, offices: Sequence[BranchOffice] | None = None
    ) -> tuple[BranchSuggestion, BranchOffice | None]:
        """What code suggests for the order, and the branch a person chose, if any."""
        found = tuple(offices) if offices is not None else await self.offices(case.tenant_id)
        suggestion = suggest_branch(
            found,
            patient_zip=case.value("patient_zip"),
            patient_state=case.value("patient_state"),
        )
        chosen_id = marked_value(case.marks, BRANCH_MARK)
        chosen = next((office for office in found if str(office.id) == chosen_id), None)
        return suggestion, chosen

    async def billing_branch_id(self, case: Case) -> UUID | None:
        """The branch the order is billed under, when it is not simply the default: the one
        a person chose, else the one code suggested. None for the default."""
        if f"{SKIPPED}branch" in case.marks:
            return None
        offices = await self.offices(case.tenant_id)
        if not offices:
            return None
        suggestion, chosen = await self.branch(case, offices)
        if chosen is not None and chosen.active:
            return chosen.id
        if suggestion.branch is not None and not suggestion.branch.default:
            return suggestion.branch.id
        return None

    # ---- the decisions ----------------------------------------------------------------

    async def decisions(self, case: Case, settings: Settings) -> Decisions:
        items = await self._store.items(case.tenant_id, case_id=case.id)
        open_reasons = {item.reason for item in items if item.state == "open"}
        found: list[Decision] = [
            self._patient(case, open_reasons),
            await self._branch_decision(case),
        ]
        reached = case.stage not in _BEFORE_READ or DIRECTORY_CHECKED in case.marks
        for key in (*PEOPLE_KEYS, "facility"):
            found.append(await self._directory_decision(case, key, reached, open_reasons))
        found.append(await self._payer(case, settings, open_reasons))
        return summary(found)

    def _patient(self, case: Case, open_reasons: set[str]) -> Decision:
        if "which_patient" in open_reasons:
            return Decision(
                "patient",
                "needed",
                "Several patients on file could be this one. Choose under Needs you.",
            )
        if case.patient_id is None:
            return Decision("patient", "pending", "Matched after the fax is read.")
        step = case.step("patient")
        if "patient:create" in case.marks:
            return Decision(
                "patient", "person", "A person chose to add a new patient.", "", "New patient"
            )
        if "patient:new" in case.marks:
            return Decision(
                "patient",
                "auto",
                "No patient on file matched, so a new patient was added.",
                "",
                "New patient",
            )
        if step is not None and step.level == "confirmed":
            return Decision(
                "patient",
                "person",
                "A person chose the patient on file.",
                "",
                "Patient on file",
                str(case.patient_id),
            )
        return Decision(
            "patient",
            "auto",
            step.reason
            if step is not None and step.reason
            else "Exact match on both names, the date of birth and one more identifier.",
            "",
            "Patient on file",
            str(case.patient_id),
        )

    async def _branch_decision(self, case: Case) -> Decision:
        offices = await self.offices(case.tenant_id)
        if not offices:
            return Decision(
                "branch",
                "auto",
                "Billed under your default billing provider: no branches are set up with an "
                "address.",
            )
        suggestion, chosen = await self.branch(case, offices)
        default = next((office for office in offices if office.default and office.active), None)
        if chosen is not None:
            return Decision(
                "branch", "person", "Chosen by a person.", "", chosen.name, str(chosen.id)
            )
        if f"{SKIPPED}branch" in case.marks:
            return Decision(
                "branch",
                "skipped",
                "A person kept the default branch.",
                "",
                default.name if default else "",
                str(default.id) if default else "",
            )
        if suggestion.branch is not None:
            return Decision(
                "branch",
                "auto",
                suggestion.reason,
                "",
                suggestion.branch.name,
                str(suggestion.branch.id),
            )
        return Decision("branch", "needed", suggestion.reason)

    async def _directory_decision(
        self, case: Case, key: DirectoryKey, reached: bool, open_reasons: set[str]
    ) -> Decision:
        name_field, npi_field = FIELDS[key]
        name, npi = case.written(name_field), case.value(npi_field)
        valid = npi_valid(npi)
        linked = _uuid(marked_value(case.marks, MARK_PREFIX[key]))
        label, entry, by = "", "", ""
        if key == "facility":
            place = await self._directory.place(case.tenant_id, linked) if linked else None
            if place is None and reached and (name or valid):
                known = await self._directory.places_like(
                    case.tenant_id, npi=npi if valid else "", name=name, fax=""
                )
                match = find_facility(known, npi=npi if valid else "", name=name)
                if match is not None and match.facility.active:
                    place, by = match.facility, "NPI" if match.by == "npi" else "name"
            if place is not None:
                label, entry = place.label, str(place.id)
        else:
            person = await self._directory.person(case.tenant_id, linked) if linked else None
            if person is None and reached and (name or valid):
                phone = case.value("physician_phone") if key == "ordering_doctor" else ""
                fax = case.value("physician_fax") if key == "ordering_doctor" else ""
                known = await self._directory.people_like(
                    case.tenant_id, npi=npi if valid else "", phone=phone, fax=fax
                )
                match = find_doctor(
                    known, npi=npi if valid else "", name=name, phone=phone, fax=fax
                )
                if match is not None and match.doctor.active:
                    person = match.doctor
                    by = "NPI" if match.by == "npi" else "name and a phone or fax number"
            if person is not None:
                label = person.label
                entry = str(person.id)
        return directory_decision(
            key,
            fax_name=name,
            fax_npi=npi,
            npi_valid=valid,
            matched_label=label,
            matched_id=entry,
            matched_by=by,
            marks=case.marks,
            open_question=key == "ordering_doctor" and "doctor_differs" in open_reasons,
            reached=reached,
        )

    async def _payer(self, case: Case, settings: Settings, open_reasons: set[str]) -> Decision:
        written = case.written("payer_name")
        if "insurance_problem" in open_reasons:
            return Decision(
                "payer",
                "needed",
                "The coverage check needs a person. Answer it under Needs you.",
                written,
            )
        if case.payer_id:
            payers = await self._payers.all(case.tenant_id)
            name = next((p.name for p in payers if p.payer_id == case.payer_id), case.payer_id)
            step = case.step("eligibility")
            if step is not None and step.level == "confirmed":
                return Decision(
                    "payer",
                    "person",
                    "A person verified the coverage.",
                    written,
                    name,
                    case.payer_id,
                )
            return Decision(
                "payer",
                "auto",
                "Matched to your payer list at the coverage check.",
                written,
                name,
                case.payer_id,
            )
        if not settings.runs("eligibility"):
            return Decision(
                "payer", "auto", "Eligibility is switched off: no payer is matched.", written
            )
        if not _later(case.stage, "eligibility") or case.stage == "eligibility":
            return Decision("payer", "pending", "Matched at the coverage check.", written)
        if not written:
            return Decision("payer", "auto", "No insurance on the fax.")
        return Decision(
            "payer",
            "auto",
            "No payer is matched. The claim check at Review says what is missing.",
            written,
        )


# ---- the desk: what people see and do --------------------------------------------------


@dataclass(frozen=True, slots=True)
class DecisionsView:
    case: Case
    decisions: Decisions
    offices: tuple[BranchOffice, ...]
    suggestion: BranchSuggestion | None


@dataclass(frozen=True, slots=True)
class CatalogueView:
    order: Order | None
    lines: tuple[LineMatch, ...]
    connected: bool
    """False when no catalogue is wired: every line shows as not matched."""


class MatchDesk:
    def __init__(
        self,
        store: Store,
        matches: Matches,
        *,
        directory: Directory,
        catalogue: Catalogue | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._matches = matches
        self._directory = directory
        self._catalogue = catalogue
        self._audit = audit
        self._now = now

    async def _case(self, tenant_id: UUID, case_id: UUID) -> Case:
        if await self._store.agent(tenant_id) is None:
            raise NotFoundError("the Intake employee is not hired")
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        return case

    async def _settings(self, tenant_id: UUID) -> Settings:
        agent = await self._store.agent(tenant_id)
        return agent.settings if agent is not None else Settings()

    async def view(self, tenant_id: UUID, case_id: UUID) -> DecisionsView:
        case = await self._case(tenant_id, case_id)
        offices = await self._matches.offices(tenant_id)
        suggestion = (await self._matches.branch(case, offices))[0] if offices else None
        decisions = await self._matches.decisions(case, await self._settings(tenant_id))
        return DecisionsView(case, decisions, offices, suggestion)

    async def decide(
        self,
        tenant_id: UUID,
        by: UUID,
        case_id: UUID,
        key: str,
        *,
        action: str,
        entry_id: str = "",
    ) -> DecisionsView:
        """A person's answer to one decision: `choose` an entry (with `entry_id`), `create`
        a directory entry from the fax, `skip`, or `reset` to what code decides."""
        known: dict[str, DecisionKey] = {str(item): item for item in DECISION_KEYS}
        chosen_key = known.get(key)
        if chosen_key is None:
            raise ValidationError("that is not a decision on an order")
        if chosen_key in ("patient", "payer"):
            raise ValidationError(
                f"the {DECISION_LABEL[chosen_key].lower()} is decided under Needs you on the order"
            )
        case = await self._case(tenant_id, case_id)
        if case.state in ("done", "closed"):
            raise ValidationError("this order is finished")
        if action == "reset":
            marks = frozenset(
                m
                for m in case.marks
                if m not in (f"{SKIPPED}{chosen_key}", f"{CHOSEN}{chosen_key}")
            )
            if chosen_key in ("branch", "referring", "pcp"):
                prefix = BRANCH_MARK if chosen_key == "branch" else MARK_PREFIX[chosen_key]
                marks = frozenset(m for m in marks if not m.startswith(prefix))
            words = "set back to what Intake decides"
        elif action == "skip":
            if chosen_key == "ordering_doctor":
                raise ValidationError("the ordering doctor cannot be skipped: a claim needs one")
            marks = (case.marks - {f"{CHOSEN}{chosen_key}"}) | {f"{SKIPPED}{chosen_key}"}
            if chosen_key == "branch":
                marks = frozenset(m for m in marks if not m.startswith(BRANCH_MARK))
            words = "skipped"
        elif action == "choose" and chosen_key == "branch":
            offices = await self._matches.offices(tenant_id)
            office = next((o for o in offices if str(o.id) == entry_id and o.active), None)
            if office is None:
                raise ValidationError("choose one of your active branches")
            marks = frozenset(
                m for m in case.marks if not m.startswith(BRANCH_MARK) and m != f"{SKIPPED}branch"
            ) | {f"{BRANCH_MARK}{office.id}"}
            words = "chosen"
        elif action in ("choose", "create"):
            directory_key: DirectoryKey = chosen_key  # type: ignore[assignment]
            entry = (
                await self._chosen_entry(tenant_id, directory_key, entry_id)
                if action == "choose"
                else await self._created_entry(case, directory_key, by)
            )
            prefix = MARK_PREFIX[directory_key]
            marks = frozenset(
                m
                for m in case.marks
                if not m.startswith(prefix) and m != f"{SKIPPED}{directory_key}"
            ) | {f"{prefix}{entry}", f"{CHOSEN}{directory_key}"}
            await self._link_on_order(case, directory_key, entry)
            words = "chosen" if action == "choose" else "added to your directory from the fax"
        else:
            raise ValidationError("that answer is not offered for this decision")
        case = replace(case, marks=marks, updated_at=self._now())
        await self._store.save_case(case)
        label = DECISION_LABEL[chosen_key]
        await self._record(case, by, f"intake.decision.{action}", key, f"{label}: {words}.")
        return await self.view(tenant_id, case_id)

    async def _chosen_entry(self, tenant_id: UUID, key: DirectoryKey, entry_id: str) -> UUID:
        found = _uuid(entry_id)
        if found is None:
            raise ValidationError("choose an entry from the directory")
        if key == "facility":
            place = await self._directory.place(tenant_id, found)
            if place is None or not place.active:
                raise ValidationError("choose an active facility from the directory")
            return place.id
        person = await self._directory.person(tenant_id, found)
        if person is None or not person.active:
            raise ValidationError("choose an active doctor from the directory")
        return person.id

    async def _created_entry(self, case: Case, key: DirectoryKey, by: UUID) -> UUID:
        """A new directory entry from what the fax says. A person asked for it, so the
        values need not be at high confidence; the NPI must still be a valid one."""
        name_field, npi_field = FIELDS[key]
        name, npi = case.written(name_field), case.value(npi_field)
        if not npi_valid(npi):
            raise ValidationError("the fax gives no valid NPI to add this entry with")
        now = self._now()
        if key == "facility":
            if not name.strip():
                raise ValidationError("the fax gives no facility name")
            place = await self._directory.add_place(
                case.tenant_id,
                by,
                Facility(
                    id=new_id(),
                    tenant_id=case.tenant_id,
                    name=" ".join(name.split())[:200],
                    created_at=now,
                    updated_at=now,
                    npi=npi,
                ),
            )
            return place.id
        first, last, credential = split_name(name)
        if not first or not last:
            raise ValidationError("the fax gives no full name to add this doctor with")
        doctor = await self._directory.add_person(
            case.tenant_id,
            by,
            Doctor(
                id=new_id(),
                tenant_id=case.tenant_id,
                first_name=first[:60],
                last_name=last[:60],
                created_at=now,
                updated_at=now,
                credential=credential,
                npi=npi,
                phone=case.value("physician_phone") if key == "ordering_doctor" else "",
            ),
        )
        return doctor.id

    async def _link_on_order(self, case: Case, key: DirectoryKey, entry: UUID) -> None:
        """An order already made keeps its doctor or facility in step with the choice."""
        if key not in ("ordering_doctor", "facility") or case.order_id is None:
            return
        order = await self._store.get_order(case.tenant_id, case.order_id)
        if order is None:
            return
        if key == "facility":
            place = await self._directory.place(case.tenant_id, entry)
            if place is None:
                return
            extras = replace(
                order.extras,
                facility_id=str(place.id),
                facility_name=place.name,
                facility_npi=place.npi,
            )
            await self._store.save_order(replace(order, extras=extras))
            return
        person = await self._directory.person(case.tenant_id, entry)
        if person is None:
            return
        await self._store.save_order(
            replace(
                order,
                physician_name=person.name,
                physician_npi=person.npi or order.physician_npi,
                extras=replace(order.extras, doctor_id=str(person.id)),
            )
        )

    async def _record(self, case: Case, by: UUID, action: str, target: str, text: str) -> None:
        await self._store.add_activity(
            Activity(
                new_id(),
                case.tenant_id,
                case.id,
                self._now(),
                "order_processor",
                "info",
                f"A person decided a match on order {case.number}. {text}",
            )
        )
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action=action,
                    target_type="intake_case",
                    target_id=str(case.id),
                    detail={"decision": target},
                )
            )

    # ---- the item catalogue ---------------------------------------------------------------

    async def catalogue(self, tenant_id: UUID, case_id: UUID) -> CatalogueView:
        case = await self._case(tenant_id, case_id)
        order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
        if order is None:
            return CatalogueView(None, (), self._catalogue is not None)
        items: Sequence[CatalogueItem] = ()
        if self._catalogue is not None and order.items:
            items = await self._catalogue.items_for(tenant_id, [item.hcpcs for item in order.items])
        picked = picks_of(case.marks)
        if self._catalogue is not None:
            # An item a person chose that is billed under another code is still shown.
            wanted = {value for value in picked.values() if value != NO_ITEM}
            missing = wanted - {str(item.id) for item in items}
            if missing:
                extra = [
                    found
                    for code in {i.hcpcs for i in order.items}
                    for found in await self._catalogue.search(tenant_id, code, limit=50)
                ]
                items = (*items, *(i for i in extra if str(i.id) in missing))
        return CatalogueView(
            order, match_lines(order.items, items, picked), self._catalogue is not None
        )

    async def search_catalogue(
        self, tenant_id: UUID, text: str, *, limit: int = 25
    ) -> tuple[CatalogueItem, ...]:
        if self._catalogue is None:
            return ()
        return tuple(await self._catalogue.search(tenant_id, text.strip()[:100], limit=limit))

    async def pick(
        self, tenant_id: UUID, by: UUID, case_id: UUID, *, hcpcs: str, item_id: str
    ) -> CatalogueView:
        """A person's catalogue item for one line: an item id, `none` for no item, or empty
        to go back to what code matches."""
        case = await self._case(tenant_id, case_id)
        order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
        code = normalise("code", hcpcs)
        if order is None or code not in {normalise("code", i.hcpcs) for i in order.items}:
            raise ValidationError("that line is not on the order")
        if item_id and item_id != NO_ITEM:
            if self._catalogue is None:
                raise ValidationError("no item catalogue is connected")
            found = _uuid(item_id)
            if found is None:
                raise ValidationError("choose an item from your catalogue")
            candidates = await self._catalogue.items_for(tenant_id, [code])
            if not any(item.id == found for item in candidates):
                searched = await self._catalogue.search(tenant_id, item_id, limit=5)
                if not any(item.id == found for item in searched):
                    raise ValidationError("choose an item from your catalogue")
        case = replace(case, marks=with_pick(case.marks, code, item_id), updated_at=self._now())
        await self._store.save_case(case)
        what = "no item" if item_id == NO_ITEM else "an item" if item_id else "back to the match"
        await self._record(case, by, "intake.catalogue.pick", code, f"Line {code}: {what}.")
        return await self.catalogue(tenant_id, case_id)

    # ---- the document filing map ----------------------------------------------------------

    async def filing(self, tenant_id: UUID) -> tuple[tuple[str, str], ...]:
        return (await self._settings(tenant_id)).filing

    async def save_filing(
        self, tenant_id: UUID, by: UUID, raw: dict[str, str]
    ) -> tuple[tuple[str, str], ...]:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("the Intake employee is not hired")
        cleaned = clean_filing(raw)
        await self._store.save_agent(
            replace(agent, settings=replace(agent.settings, filing=cleaned))
        )
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action="intake.filing.save",
                    target_type="intake_settings",
                    target_id=str(tenant_id),
                    detail={"kinds": len(cleaned)},
                )
            )
        return cleaned
