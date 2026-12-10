# pyright: reportPrivateUsage=false
"""No database transaction is held open across a slow outside call on the reading path.

The API's database role closes a connection left idle in a transaction for 15 s (the
worker's for 60 s). Reading a fax with the document reader and the model takes longer,
so the engine ends the transaction (`Engine.commit`) before the reader, the page sorter
and the field readers, and keeps what they found in a new, short one. Here every store
and service call opens a pretend transaction, `commit` ends it, and every reader call
fails the test when one is open. Synthetic data only."""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Any, cast

import pytest

from connect.integrations.ports import (
    DocumentReadError,
    DocumentText,
    FieldQuestion,
    OutsideSystemError,
    ProposedValue,
    SortedPage,
)
from connect.modules.intake.application.collector import FaxCollector
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.engine import READ_LEASE, READING, Checkpoint, Engine
from connect.modules.intake.application.ports import Store
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.infrastructure.simulators import KeywordSorter, LabelReader, TextWords
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, SecondLabelReader, World
from connect.modules.intake.tests.test_collector import Mailbox, _mail

ADMIN = Actor(user_id=USER, administrator=True)


class Watch:
    """A pretend database transaction: any store or service call opens it, `commit` and
    `rollback` end it. A reader called while it is open is a violation."""

    def __init__(self) -> None:
        self.open = False
        self.commits = 0
        self.called: list[str] = []
        self.violations: list[str] = []
        self.on_loop: list[str] = []
        self.loop_thread = threading.get_ident()

    async def commit(self) -> None:
        self.open = False
        self.commits += 1

    async def rollback(self) -> None:
        self.open = False

    def outside(self, name: str) -> None:
        self.called.append(name)
        if self.open:
            self.violations.append(name)
        if threading.get_ident() == self.loop_thread:
            # A blocking call (the reader polls with time.sleep) must not hold the loop.
            self.on_loop.append(name)


class Watched:
    """Wraps a store or a service: each of its async calls is a database statement."""

    def __init__(self, inner: object, watch: Watch) -> None:
        self._inner = inner
        self._watch = watch

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if not inspect.iscoroutinefunction(attr):
            return attr

        async def call(*args: Any, **kwargs: Any) -> Any:
            self._watch.open = True
            return await attr(*args, **kwargs)

        return call


class Words(TextWords):
    def __init__(self, watch: Watch) -> None:
        self.watch = watch
        self.fail: list[Exception] = []
        self.during: Callable[[], None] | None = None

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        self.watch.outside("document reader")
        if self.during is not None:
            self.during()
        if self.fail:
            raise self.fail.pop(0)
        return super().read(data=data, content_type=content_type)


class Sorter(KeywordSorter):
    def __init__(self, watch: Watch) -> None:
        self.watch = watch

    def sort(self, *, text: DocumentText, kinds: Sequence[str]) -> Sequence[SortedPage]:
        self.watch.outside("page sorter")
        return super().sort(text=text, kinds=kinds)


class First(LabelReader):
    def __init__(self, watch: Watch) -> None:
        self.watch = watch
        self.fail: list[Exception] = []
        self.during: Callable[[], None] | None = None

    def propose(
        self,
        *,
        data: bytes,
        content_type: str,
        text: DocumentText | None,
        fields: Sequence[FieldQuestion],
        pages: Sequence[int] | None = None,
    ) -> Sequence[ProposedValue]:
        self.watch.outside("first field reader")
        if self.during is not None:
            during, self.during = self.during, None
            during()
        if self.fail:
            raise self.fail.pop(0)
        return super().propose(
            data=data, content_type=content_type, text=text, fields=fields, pages=pages
        )


class Second(SecondLabelReader):
    def __init__(self, watch: Watch) -> None:
        self.watch = watch

    def propose(
        self,
        *,
        data: bytes,
        content_type: str,
        text: DocumentText | None,
        fields: Sequence[FieldQuestion],
        pages: Sequence[int] | None = None,
    ) -> Sequence[ProposedValue]:
        self.watch.outside("second field reader")
        return super().propose(
            data=data, content_type=content_type, text=text, fields=fields, pages=pages
        )


class Rig:
    """The sample client, with its store and services watched, and the readers checking
    that no transaction is open when they are called."""

    def __init__(self, *, commit: bool = True) -> None:
        self.world = World()
        self.watch = Watch()
        self.words = Words(self.watch)
        self.first = First(self.watch)
        world, watch = self.world, self.watch
        self.store = cast(Store, Watched(world.store, watch))
        outside = replace(
            world.outside,
            words=self.words,
            sorter=Sorter(watch),
            first=self.first,
            second=Second(watch),
        )

        def watched(service: object) -> Any:
            return Watched(service, watch)

        self.engine = Engine(
            self.store,
            outside,
            lists=watched(world.lists),
            directory=watched(world.directory),
            payers=watched(world.payers),
            contacts=watched(world.contacts),
            profiles=watched(world.profiles),
            policies=watched(world.policies),
            authorizations=watched(world.authorizations),
            messaging=watched(world.messaging),
            paperwork=world.paperwork,
            now=lambda: world.clock,
        )
        if commit:
            self.engine.commit = watch.commit
        self.desk = IntakeDesk(self.store, self.engine, files=world.files, now=lambda: world.clock)

    async def upload(self, text: str = CPAP_FAX) -> list[Case]:
        return await self.desk.upload(
            TENANT, ADMIN, data=text.encode(), content_type="text/plain", name="fax.txt"
        )

    def clean(self) -> None:
        """Every reader ran, never inside a transaction and never on the event loop."""
        assert {"document reader", "page sorter", "first field reader"} <= set(self.watch.called)
        assert self.watch.violations == []
        assert self.watch.on_loop == []


def _shape(case: Case) -> tuple[str, str, str, str | None, int]:
    return (case.stage, case.state, case.waiting_for, case.reason, len(case.values))


async def test_an_uploaded_fax_is_read_with_no_transaction_open_and_ends_as_before() -> None:
    rig = Rig()
    cases = await rig.upload()
    rig.clean()
    assert rig.watch.commits >= 2
    # The same order as the engine without the boundary (the whole request one transaction).
    before = World()
    plain = await before.desk.upload(
        TENANT, ADMIN, data=CPAP_FAX.encode(), content_type="text/plain", name="fax.txt"
    )
    assert [_shape(case) for case in cases] == [_shape(case) for case in plain]
    # The case does not stay waiting on the reading.
    assert all(case.waiting_for != READING for case in rig.world.store.cases.values())


async def test_the_test_fails_when_the_transaction_is_held_across_the_reader() -> None:
    """Without the boundary (the old way) the readers run inside the transaction."""
    rig = Rig(commit=False)
    await rig.upload()
    assert {"document reader", "page sorter", "first field reader"} <= set(rig.watch.violations)


async def test_emailed_attachments_are_read_with_no_transaction_open() -> None:
    rig = Rig()
    collector = FaxCollector(rig.store, rig.engine, now=lambda: rig.world.clock)
    checkpoint = Checkpoint(keep=rig.watch.commit, undo=rig.watch.rollback)
    taken, _newest = await collector.collect_mailbox(
        TENANT,
        Mailbox([_mail("m1")]),
        start=rig.world.clock - timedelta(hours=1),
        since=None,
        checkpoint=checkpoint,
    )
    assert taken.received == 1 and checkpoint.failures == []
    rig.clean()
    assert len(rig.world.store.cases) == 1


async def test_the_pass_reads_again_with_no_transaction_open() -> None:
    rig = Rig()
    # The model is down at first: the order waits and the pass reads it again.
    rig.first.fail = [OutsideSystemError("the model did not answer")]
    case = (await rig.upload())[0]
    assert (case.stage, case.state) == ("read", "waiting")
    rig.watch.violations.clear()
    rig.world.later(minutes=1)
    checkpoint = Checkpoint(keep=rig.watch.commit, undo=rig.watch.rollback)
    assert await rig.engine.run_due(TENANT, checkpoint=checkpoint) == 1
    assert checkpoint.failures == []
    rig.clean()
    assert rig.world.store.cases[case.id].stage != "read"


async def test_read_it_again_and_taking_a_fax_back_read_with_no_transaction_open() -> None:
    rig = Rig()
    rig.words.fail = [DocumentReadError("the page is blank")]
    assert await rig.upload() == []
    (case,) = rig.world.store.cases.values()
    assert case.reason == "unreadable_fax"
    item = next(i for i in rig.world.store.needs.values() if i.case_id == case.id)
    rig.watch.violations.clear()
    await rig.engine.resolve(TENANT, item.id, Resolution("read_again"), by=USER)
    # The order read from it is moved on by the pass.
    assert await rig.engine.run_due(TENANT) == 1
    rig.clean()
    fax = rig.world.store.faxes[case.fax_id]
    assert fax.state == "sorted"

    # Rejected, then taken back in: read again the same way.
    await rig.desk.reject_fax(TENANT, ADMIN, fax.id, reason="DUP", comment="")
    rig.watch.called.clear()
    again = await rig.desk.restore_fax(TENANT, ADMIN, fax.id)
    assert len(again) == 1
    rig.clean()


async def test_a_process_test_run_reads_its_sample_with_no_transaction_open() -> None:
    rig = Rig()
    kinds, values = await rig.engine.read_sample(
        TENANT, data=CPAP_FAX.encode(), content_type="text/plain"
    )
    assert kinds and values
    rig.clean()


async def test_an_unexpected_failure_while_reading_keeps_the_fax_for_a_person() -> None:
    rig = Rig()
    rig.words.fail = [RuntimeError("connection reset")]
    # As any fax that cannot be read: no order is returned, and a person is asked.
    assert await rig.upload() == []
    # Not lost: the fax is kept, marked unreadable, and a person can read it again.
    cases = list(rig.world.store.cases.values())
    assert [case.reason for case in cases] == ["unreadable_fax"]
    fax = rig.world.store.faxes[cases[0].fax_id]
    assert fax.state == "failed"
    assert fax.problem == "The reading stopped part way. Read it again."
    item = next(i for i in rig.world.store.needs.values() if i.case_id == cases[0].id)
    assert [choice.key for choice in item.choices] == ["read_again", "close"]
    await rig.engine.resolve(TENANT, item.id, Resolution("read_again"), by=USER)
    assert rig.world.store.faxes[fax.id].state == "sorted"


async def test_a_failure_while_the_model_reads_leaves_the_order_to_be_read_again() -> None:
    rig = Rig()
    rig.first.fail = [RuntimeError("the process stopped")]
    with pytest.raises(RuntimeError):
        await rig.upload()
    # What was kept before the model was called: the fax, sorted, and its case waiting on
    # the reading until the lease runs out. Nothing is lost.
    fax = next(iter(rig.world.store.faxes.values()))
    assert fax.state == "sorted"
    (case,) = rig.world.store.cases.values()
    assert (case.state, case.waiting_for) == ("waiting", READING)
    assert case.wait_until == rig.world.clock + READ_LEASE
    # The pass leaves it alone while the reading may still be going on.
    assert await rig.engine.run_due(TENANT) == 0
    # Then reads it again, and the order ends as any other.
    rig.world.later(minutes=11)
    assert await rig.engine.run_due(TENANT) == 1
    after = rig.world.store.cases[case.id]
    assert after.waiting_for != READING and after.stage != "read"
    assert after.values


async def test_a_case_moved_on_while_its_fax_was_read_keeps_what_was_done() -> None:
    rig = Rig()
    store = rig.world.store

    def closed_by_a_person() -> None:
        (case,) = store.cases.values()
        store.cases[case.id] = replace(case, state="closed", detail="Closed by a person.")

    rig.first.during = closed_by_a_person
    (case,) = await rig.upload()
    assert (case.state, case.detail) == ("closed", "Closed by a person.")
    assert store.cases[case.id].values == ()


async def test_a_fax_sorted_by_someone_else_while_it_was_read_opens_no_second_case() -> None:
    rig = Rig()
    fax = await rig.engine.receive(
        TENANT, data=CPAP_FAX.encode(), content_type="text/plain", source="upload", sender="t"
    )
    store = rig.world.store

    def sorted_meanwhile() -> None:
        store.faxes[fax.id] = replace(store.faxes[fax.id], state="sorted")
        rig.words.during = None

    rig.words.during = sorted_meanwhile
    assert await rig.engine.sort(TENANT, fax.id) == []
    assert store.cases == {}
