"""Regression tests: cache outages, combined reset + set, reset fallbacks, lock precedence, strict JSON, CLI errors."""

import datetime as dt
import json
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import override_settings
from django.urls import reverse

from django_dials import dials
from django_dials.fields import same_value
from django_dials.models import DialChange, DialValue
from django_dials.signals import dial_changed
from django_dials.store import DialStore, store
from tests.test_regressions import unchanged_post
from tests.testapp.dials import BillingDials, SiteDials

pytestmark = pytest.mark.django_db(transaction=True)
KEY = 'billing.trial_days'


def run(*args):
    out = StringIO()
    call_command('dials', *args, stdout=out, stderr=StringIO())
    return out.getvalue()


@pytest.fixture
def signals():
    received = []

    def receiver(**kwargs):
        received.append((kwargs['key'], kwargs['old_value'], kwargs['new_value']))

    dial_changed.connect(receiver)
    yield received
    dial_changed.disconnect(receiver)


@pytest.fixture
def cache_down(monkeypatch):
    """A context manager: every cache call fails inside it, and the cache keeps its old data."""

    def boom(*args, **kwargs):
        raise ConnectionError('cache down')

    def outage():
        context = monkeypatch.context()
        patch = context.__enter__()
        for method in ('get', 'set', 'add'):
            patch.setattr(type(cache._connections[cache._alias]), method, boom)
        return context

    return outage


# 1. a write during a cache outage survives the cache coming back with its old stamp and snapshot


def test_write_during_cache_outage_is_kept_after_recovery(cache_down):
    dials.set(KEY, 20)
    assert BillingDials.trial_days == 20  # the snapshot is now in the cache
    outage = cache_down()
    dials.set(KEY, 21)
    assert BillingDials.trial_days == 21
    outage.__exit__(None, None, None)
    assert BillingDials.trial_days == 21
    assert DialStore().get(KEY) == 21  # another process, starting after the outage


def test_worker_that_saw_the_outage_does_not_return_to_the_old_snapshot(cache_down):
    dials.set(KEY, 20)
    worker = DialStore()
    assert worker.get(KEY) == 20
    outage = cache_down()
    DialStore().set(KEY, 21)  # a process that exits without another read, e.g. a management command
    assert worker.get(KEY) == 21
    outage.__exit__(None, None, None)
    assert worker.get(KEY) == 21
    assert DialStore().get(KEY) == 21


# 2. a reset and a set submitted together are validated as one change


def test_admin_reset_and_set_are_validated_together(client):
    client.force_login(User.objects.create_superuser('root', 'root@example.com', 'pw'))
    dials.set('billing.max_trial_days', 90)
    dials.set(KEY, 80)
    data = {**unchanged_post(BillingDials), 'trial_days': '30', 'reset__max_trial_days': 'on'}
    response = client.post(reverse('admin:django_dials_group', args=['billing']), data)
    assert response.status_code == 302
    assert (BillingDials.trial_days, BillingDials.max_trial_days) == (30, 60)


# 3. resets report, and validate, the value that is really in effect afterwards


@override_settings(DIALS_ENVIRONMENT='prod')
def test_unscoped_reset_restores_the_default_over_both_rows(signals):
    dials.set(KEY, 20, environment='')
    dials.set(KEY, 25, environment='prod')
    DialValue.objects.update_or_create(key=KEY, environment='', defaults={'value': 20})
    signals.clear()
    assert dials.reset(KEY)
    assert BillingDials.trial_days == 30  # the prod default
    assert signals == [(KEY, 25, 30)]
    assert DialChange.objects.filter(key=KEY, action='reset').count() == 2


def test_unscoped_reset_leaves_other_environments_alone():
    dials.set(KEY, 25, environment='prod')
    dials.set(KEY, 20)
    dials.reset(KEY)
    assert list(DialValue.objects.values_list('environment', 'value')) == [('prod', 25)]


@override_settings(DIALS_ENVIRONMENT='prod', DIALS_SCOPE_VALUES_BY_ENVIRONMENT=True)
def test_scoped_reset_falls_back_to_the_global_value(signals):
    DialValue.objects.create(key=KEY, environment='', value=20)
    dials.set(KEY, 25)
    signals.clear()
    assert 'the global value 20 applies' in run('reset', KEY)
    assert BillingDials.trial_days == 20
    assert signals == [(KEY, 25, 20)]


@override_settings(DIALS_ENVIRONMENT='prod', DIALS_SCOPE_VALUES_BY_ENVIRONMENT=True)
def test_scoped_reset_is_validated_against_the_global_value():
    DialValue.objects.create(key=KEY, environment='', value=80)
    dials.set(KEY, 25)
    with pytest.raises(ValidationError, match='maximum trial'):
        dials.reset(KEY)  # the global 80 would exceed the maximum of 60
    assert BillingDials.trial_days == 25


# 4. JSON changes that == considers equal


@pytest.mark.parametrize(('old', 'new'), [(1, True), ([0], [False]), ({'a': {'b': 1}}, {'a': {'b': 1.0}})])
def test_json_type_changes_are_saved(old, new):
    dials.set('site.features', old)
    assert dials.set('site.features', new)
    assert same_value(SiteDials.features, new)
    assert not dials.set('site.features', new)


# 5. environment variables win over DIALS_OVERRIDES


@override_settings(DIALS_OVERRIDES={KEY: 7})
def test_env_var_lock_beats_settings_lock(monkeypatch):
    monkeypatch.setenv('DIALS_BILLING__TRIAL_DAYS', '5')
    store.clear_local()
    assert BillingDials.trial_days == 5
    assert dials.describe(KEY).source == 'locked-env'
    with override_settings(DIALS_ENV_VAR_OVERRIDES=False):
        assert BillingDials.trial_days == 7
        assert dials.describe(KEY).source == 'locked-settings'


# 6. prune is audited


def test_prune_writes_an_audit_row():
    DialValue.objects.create(key='gone.dial', value='x')
    run('prune')
    assert not DialChange.objects.exists()
    run('prune', '--yes', '--by', 'ops')
    change = DialChange.objects.get(key='gone.dial')
    assert (change.old_value, change.changed_by_repr, change.source) == ('x', 'ops', 'cli')
    assert not DialValue.objects.exists()


# 7. unusable import files


@pytest.mark.parametrize('content', [b'{bad', b'\xff\xfe', b'[1]', b'{"values": 3}'])
def test_import_of_an_unusable_file_is_a_command_error(tmp_path, content):
    path = tmp_path / 'dials.json'
    path.write_bytes(content)
    with pytest.raises(CommandError, match='dials.json is not'):
        run('import', str(path))


def test_import_of_a_missing_file_is_a_command_error(tmp_path):
    with pytest.raises(CommandError, match='Could not read'):
        run('import', str(tmp_path / 'missing.json'))


def test_import_still_reads_stdin(monkeypatch):
    monkeypatch.setattr('sys.stdin', StringIO(json.dumps({'values': {KEY: 21}})))
    run('import', '-')
    assert BillingDials.trial_days == 21


# 8. values JSON cannot hold


@pytest.mark.parametrize('value', [{'day': dt.date(2027, 1, 1)}, {'ratio': float('nan')}, {'tags': {'a'}}])
def test_json_dial_rejects_values_json_cannot_hold(value):
    with pytest.raises(ValidationError, match='cannot be stored as JSON'):
        dials.set('site.features', value)
    assert not DialValue.objects.exists()
