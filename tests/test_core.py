import datetime as dt
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings

from django_dials import dials, encryption, override_dials
from django_dials.exceptions import DialLockedError, UnknownDialError
from django_dials.models import DialChange, DialValue
from django_dials.signals import dial_changed
from django_dials.store import DialStore, store
from tests.testapp.dials import BillingDials, SiteDials

pytestmark = pytest.mark.django_db(transaction=True)


def test_defaults_and_typed_access():
    assert BillingDials.trial_days == 14
    assert dials.billing.trial_days == 14
    assert dials['billing.price'] == Decimal('9.99')
    assert SiteDials.allowed_domains == ['example.com']
    assert BillingDials.launch_at is None
    assert BillingDials.grace == dt.timedelta(days=3)


def test_reading_never_writes_defaults():
    assert BillingDials.trial_days == 14
    assert not DialValue.objects.exists()


def test_unknown_key():
    with pytest.raises(UnknownDialError):
        dials['billing.nope']
    with pytest.raises(AttributeError):
        dials.nope  # noqa: B018
    with pytest.raises(AttributeError):
        dials.billing.nope  # noqa: B018
    assert getattr(dials.billing, 'nope', 'fallback') == 'fallback'


def test_set_persists_with_audit_trail():
    user = get_user_model().objects.create(username='alice')
    dials.set('billing.trial_days', '21', user=user, reason='Holiday promo', source='admin')
    assert BillingDials.trial_days == 21
    row = DialValue.objects.get(key='billing.trial_days')
    assert row.value == 21 and row.updated_by == user and row.updated_by_repr == 'alice' and row.revision == 1
    change = DialChange.objects.get(key='billing.trial_days')
    assert (change.old_value, change.new_value, change.reason, change.changed_by_repr) == (
        None,
        21,
        'Holiday promo',
        'alice',
    )

    dials.set('billing.trial_days', 30, user=user)
    assert DialValue.objects.get(key='billing.trial_days').revision == 2
    assert DialChange.objects.filter(key='billing.trial_days').count() == 2


def test_unchanged_value_is_not_rewritten():
    dials.set('billing.trial_days', 21)
    dials.set('billing.trial_days', 21)
    assert DialChange.objects.count() == 1


def test_validation_errors():
    with pytest.raises(ValidationError):
        dials.set('billing.trial_days', 500)
    with pytest.raises(ValidationError):
        dials.set('billing.currency', 'gbp')
    with pytest.raises(ValidationError):
        dials.set('site.support_email', 'not-an-email')
    assert not DialValue.objects.exists()


def test_cross_field_validation():
    with pytest.raises(ValidationError, match='maximum trial'):
        dials.set('billing.trial_days', 80)
    dials.set_many({'billing.trial_days': 80, 'billing.max_trial_days': 85})
    assert BillingDials.trial_days == 80


def test_reset_and_rollback():
    dials.set('billing.trial_days', 21)
    dials.set('billing.trial_days', 28)
    first = DialChange.objects.filter(key='billing.trial_days').order_by('pk').first()
    assert dials.reset('billing.trial_days')
    assert BillingDials.trial_days == 14
    store.rollback(first.pk)
    assert BillingDials.trial_days == 21
    assert DialChange.objects.filter(key='billing.trial_days').values_list('action', flat=True).first() == 'rollback'


def test_reads_are_served_from_memory():
    dials.set('billing.trial_days', 21)
    assert BillingDials.trial_days == 21
    with override_settings(DIALS_LOCAL_CACHE_TTL=60):
        BillingDials.trial_days  # noqa: B018 - warm
        with CaptureQueriesContext(connection) as ctx:
            for _ in range(100):
                assert BillingDials.trial_days == 21
                assert SiteDials.maintenance is False
        assert len(ctx.captured_queries) == 0


def test_one_query_loads_everything():
    dials.set_many({'billing.trial_days': 21, 'site.maintenance': True})
    store.clear_local()
    from django.core.cache import cache

    cache.clear()
    with CaptureQueriesContext(connection) as ctx:
        assert BillingDials.trial_days == 21
        assert SiteDials.maintenance is True
        assert BillingDials.price == Decimal('9.99')
    assert len(ctx.captured_queries) == 1


def test_change_in_one_process_is_seen_by_another():
    other_process = DialStore()
    assert other_process.get('billing.trial_days') == 14
    dials.set('billing.trial_days', 33)  # written through the module-level store
    assert other_process.get('billing.trial_days') == 33


def test_second_process_reuses_cached_snapshot():
    dials.set('billing.trial_days', 33)
    assert BillingDials.trial_days == 33  # populates the shared snapshot
    other_process = DialStore()
    with CaptureQueriesContext(connection) as ctx:
        assert other_process.get('billing.trial_days') == 33
    assert len(ctx.captured_queries) == 0


def test_database_outage_keeps_last_known_values(monkeypatch):
    dials.set('billing.trial_days', 33)
    assert BillingDials.trial_days == 33
    from django.core.cache import cache

    cache.clear()  # force a reload attempt
    monkeypatch.setattr(store, '_query_db', lambda: None)
    assert BillingDials.trial_days == 33


def test_database_unavailable_at_startup_uses_defaults(monkeypatch):
    monkeypatch.setattr(store, '_query_db', lambda: None)
    assert BillingDials.trial_days == 14


def test_environment_defaults():
    with override_settings(DIALS_ENVIRONMENT='prod'):
        assert BillingDials.trial_days == 30
        assert dials.describe('billing.trial_days').source == 'env-default'
    with override_settings(DIALS_ENVIRONMENT='stage'):
        assert BillingDials.trial_days == 14


def test_environment_scoped_values():
    with override_settings(DIALS_ENVIRONMENT='stage', DIALS_SCOPE_VALUES_BY_ENVIRONMENT=True):
        dials.set('billing.trial_days', 7)
        assert BillingDials.trial_days == 7
    with override_settings(DIALS_ENVIRONMENT='prod', DIALS_SCOPE_VALUES_BY_ENVIRONMENT=True):
        assert BillingDials.trial_days == 30
    dials.set('billing.trial_days', 20)  # global row, used where no env row exists
    with override_settings(DIALS_ENVIRONMENT='dev'):
        assert BillingDials.trial_days == 20
    with override_settings(DIALS_ENVIRONMENT='stage'):
        assert BillingDials.trial_days == 7


def test_locked_by_env_var(monkeypatch):
    monkeypatch.setenv('DIALS_BILLING__TRIAL_DAYS', '45')
    store.clear_local()
    assert BillingDials.trial_days == 45
    assert dials.describe('billing.trial_days').is_locked
    with pytest.raises(DialLockedError):
        dials.set('billing.trial_days', 10)


def test_locked_by_settings():
    with override_settings(DIALS_OVERRIDES={'site.maintenance': True}):
        assert SiteDials.maintenance is True
        assert dials.describe('site.maintenance').source == 'locked-settings'


def test_secret_is_encrypted_at_rest():
    dials.set('billing.stripe_key', 'sk_live_123')
    row = DialValue.objects.get(key='billing.stripe_key')
    assert encryption.is_encrypted(row.value)
    assert 'sk_live_123' not in str(row.value)
    assert 'sk_live_123' not in str(DialChange.objects.get(key='billing.stripe_key').new_value)
    store.clear_local()
    assert BillingDials.stripe_key == 'sk_live_123'
    assert BillingDials.dial('stripe_key').display('sk_live_123') == '••••••••'


def test_key_rotation():
    from cryptography.fernet import Fernet

    dials.set('billing.stripe_key', 'sk_live_123')
    new_key = Fernet.generate_key().decode()
    with override_settings(DIALS_ENCRYPTION_KEYS=[new_key, 'i6QVJfjD6iZ3Wq7WQ7v6Q5Hc0n5d1bqYb9JvV1J7r0Y=']):
        assert BillingDials.stripe_key == 'sk_live_123'
        row = DialValue.objects.get(key='billing.stripe_key')
        rotated = encryption.rotate(row.value)
        with override_settings(DIALS_ENCRYPTION_KEYS=[new_key]):
            assert encryption.decrypt(rotated) == 'sk_live_123'


def test_override_dials_decorator_and_context():
    with override_dials(billing__trial_days=3):
        assert BillingDials.trial_days == 3
        with override_dials({'billing.trial_days': 4}):
            assert BillingDials.trial_days == 4
        assert BillingDials.trial_days == 3
    assert BillingDials.trial_days == 14

    @override_dials(site__maintenance=True)
    def check():
        return SiteDials.maintenance

    assert check() is True
    with pytest.raises(ValidationError), override_dials(billing__trial_days=1000):
        pass


def test_signal_sent_after_commit():
    received = []

    def handler(**kwargs):
        received.append((kwargs['key'], kwargs['old_value'], kwargs['new_value']))

    dial_changed.connect(handler)
    try:
        dials.set('billing.trial_days', 21)
        dials.set('billing.trial_days', 22)
    finally:
        dial_changed.disconnect(handler)
    assert received == [('billing.trial_days', None, 21), ('billing.trial_days', 21, 22)]


def test_types_roundtrip():
    dials.set_many(
        {
            'billing.price': '12.50',
            'billing.launch_at': '2027-01-01T09:00:00+00:00',
            'billing.grace': '2 00:00:00',
            'site.allowed_domains': 'a.com\nb.com\n',
            'site.features': {'beta': True},
        }
    )
    store.clear_local()
    assert BillingDials.price == Decimal('12.50')
    assert BillingDials.launch_at == dt.datetime(2027, 1, 1, 9, tzinfo=dt.timezone.utc)
    assert BillingDials.grace == dt.timedelta(days=2)
    assert SiteDials.allowed_domains == ['a.com', 'b.com']
    assert SiteDials.features == {'beta': True}


def test_group_class_is_read_only():
    with pytest.raises(AttributeError):
        BillingDials.trial_days = 5
    with pytest.raises(AttributeError):
        dials.billing.trial_days = 5
