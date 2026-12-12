"""Regression tests for the second review: dirty flag, unreadable rows, size cap, parsers, environment fallback."""

import os
from unittest import mock

import pytest
from django.core.checks import run_checks
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext, override_settings

from django_dials import dials
from django_dials.conf import dials_settings, resolve_environment
from django_dials.models import DialValue
from django_dials.store import store
from tests.testapp.dials import BillingDials, KitchenSinkDials, SiteDials

pytestmark = pytest.mark.django_db(transaction=True)


def test_rolled_back_write_does_not_leave_reads_on_the_database():
    assert BillingDials.trial_days == 14  # warm the snapshot
    with pytest.raises(RuntimeError), transaction.atomic():
        dials.set('billing.trial_days', 21)
        raise RuntimeError('abort')
    with override_settings(DIALS_LOCAL_CACHE_TTL=60):
        BillingDials.trial_days  # noqa: B018 - first read after the rollback resets the flag
        with CaptureQueriesContext(connection) as ctx:
            for _ in range(20):
                assert BillingDials.trial_days == 14
    assert len(ctx.captured_queries) == 0


def test_dirty_flag_is_per_thread():
    import threading

    seen = {}

    def other_thread():
        try:
            seen['dirty'] = store._uncommitted_snapshot() is not None
        finally:
            connection.close()

    with transaction.atomic():
        dials.set('billing.trial_days', 21)
        assert store._uncommitted_snapshot() is not None
        t = threading.Thread(target=other_thread)
        t.start()
        t.join()
    assert seen['dirty'] is False


def test_unreadable_row_yields_default_and_is_flagged_in_admin():
    DialValue.objects.create(key='billing.trial_days', value='not-an-int')
    assert BillingDials.trial_days == 14
    state = dials.describe('billing.trial_days')
    assert state.source == 'unreadable' and state.value == 14 and 'not-an-int' in state.error


def test_undecryptable_secret_yields_default(settings):
    from cryptography.fernet import Fernet

    dials.set('billing.stripe_key', 'sk_1')
    settings.DIALS_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    store.clear_local()
    assert BillingDials.stripe_key == ''
    assert dials.describe('billing.stripe_key').source == 'unreadable'


def test_oversized_value_rejected_before_any_write():
    with pytest.raises(ValidationError, match='bytes'):
        dials.set('site.features', {'blob': 'x' * (64 * 1024)})
    assert not DialValue.objects.exists()
    with override_settings(DIALS_MAX_VALUE_BYTES=100), pytest.raises(ValidationError):
        dials.set('site.banner', 'y' * 200)


@pytest.mark.parametrize(
    ('key', 'raw'),
    [
        ('site.allowed_domains', '[1,'),
        ('kitchen_sink.choices', '[1,'),
        ('kitchen_sink.choices', '{"a": 1}'),
    ],
)
def test_malformed_list_input_is_a_validation_error(key, raw):
    with pytest.raises(ValidationError):
        dials.set(key, raw)


def test_text_list_keeps_a_json_object_line_as_text():
    assert SiteDials.dial('allowed_domains').clean('{"a": 1}') == ['{"a": 1}']


def test_invalid_locked_value_fails_system_check(monkeypatch):
    monkeypatch.setenv('DIALS_BILLING__TRIAL_DAYS', 'lots')
    store.clear_local()
    ids = {e.id for e in run_checks(tags=['dials'])}
    assert 'dials.E004' in ids


def test_environment_resolution_order(settings):
    with mock.patch.dict(os.environ, {'ENVIRONMENT': 'Stage ', 'DIALS_ENVIRONMENT': 'dev'}, clear=False):
        del settings.DIALS_ENVIRONMENT
        assert not hasattr(settings, 'ENVIRONMENT')
        assert resolve_environment() == 'dev'  # $DIALS_ENVIRONMENT before $ENVIRONMENT
        del os.environ['DIALS_ENVIRONMENT']
        assert resolve_environment() == 'stage'  # normalised
        settings.ENVIRONMENT = 'Prod'
        assert resolve_environment() == 'prod'  # settings.ENVIRONMENT before any env var
        settings.DIALS_ENVIRONMENT = ''
        assert resolve_environment() == ''  # an explicit DIALS_ENVIRONMENT wins, even when empty
        assert dials_settings.ENVIRONMENT == ''


def test_modified_badge_ignores_other_environments(client):
    from django.contrib.auth.models import User
    from django.urls import reverse

    client.force_login(User.objects.create_superuser('root', 'r@example.com', 'pw'))
    dials.set('billing.trial_days', 21, environment='prod')
    with override_settings(DIALS_ENVIRONMENT='stage'):
        page = client.get(reverse('admin:django_dials_dialvalue_changelist')).content.decode()
    assert 'changed' not in page.split('Recent changes')[0]
    assert KitchenSinkDials.flag is True and SiteDials.maintenance is False
