"""Concurrent writers. Needs a database with row locks, so it is skipped on SQLite."""

import threading

import pytest
from django.db import connection, connections

from django_dials import dials
from django_dials.models import DialChange, DialValue
from tests.testapp.dials import BillingDials

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor == 'sqlite', reason='SQLite has no row locks'),
]
KEY = 'billing.trial_days'


@pytest.mark.parametrize('existing', [False, True], ids=['first-write', 'existing-row'])
def test_concurrent_writes_are_serialised(existing):
    if existing:
        dials.set(KEY, 50)
    values = list(range(20, 28))
    barrier = threading.Barrier(len(values), timeout=20)
    errors = []

    def write(value):
        try:
            barrier.wait()
            dials.set(KEY, value)
        except Exception as exc:  # noqa: BLE001 - reported by the main thread
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=write, args=(v,)) for v in values]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    row = DialValue.objects.get(key=KEY)
    assert row.revision == len(values) + existing  # no lost update
    changes = list(DialChange.objects.order_by('pk').values_list('old_value', 'new_value'))
    assert sorted(new for _, new in changes) == sorted(values + [50] * existing)
    assert BillingDials.trial_days == row.value
    # Every change starts from the value the one before it left: the trail is one unbroken chain.
    by_old = dict(changes)
    assert len(by_old) == len(changes)
    value = None
    for _ in changes:
        value = by_old[value]
    assert value == row.value
