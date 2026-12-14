"""Platform base (a): `new_id()` makes time-ordered UUIDv7 ids."""

from connect.platform.common.ids import new_id


def test_ids_are_version_7():
    assert all(new_id().version == 7 for _ in range(50))


def test_ids_sort_ascending_in_creation_order():
    ids = [new_id() for _ in range(200)]
    assert ids == sorted(ids)
    assert [str(i) for i in ids] == sorted(str(i) for i in ids)


def test_a_thousand_ids_are_unique():
    assert len({new_id() for _ in range(1000)}) == 1000
