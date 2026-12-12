"""Regression tests for the independent review: inheritance, token leaks, shared mutables, stale forms."""

import datetime as dt
import json
from io import StringIO

import pytest
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone

import django_dials as d
from django_dials import dials
from django_dials.exceptions import DialLockedError, DialsConfigurationError
from django_dials.models import DialChange, DialValue
from django_dials.registry import registry
from django_dials.signals import dial_changed
from django_dials.store import store
from tests.test_regressions import unchanged_post
from tests.testapp.dials import BillingDials, KitchenSinkDials, SiteDials

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def superuser_client(client):
    client.force_login(User.objects.create_superuser('root', 'root@example.com', 'pw'))
    return client


def group_url(ns):
    return reverse('admin:django_dials_group', args=[ns])


# 1. inheritance


def test_overriding_an_inherited_dial_uses_the_child_declaration():
    class Base(d.DialGroup):
        enabled = d.BooleanDial(False)
        limit = d.IntegerDial(1)

        class Meta:
            abstract = True

    class ParentDials(Base):
        pass

    class ChildDials(ParentDials):
        enabled = d.BooleanDial(True)

    try:
        assert ChildDials.enabled is True and ParentDials.enabled is False
        assert ParentDials.dial('enabled').group is ParentDials
        assert ChildDials.dial('enabled').group is ChildDials
        assert ChildDials.dial('limit') is not ParentDials.dial('limit')
    finally:
        registry.unregister(ParentDials)
        registry.unregister(ChildDials)


def test_reserved_dial_names_and_namespaces_are_rejected():
    with pytest.raises(DialsConfigurationError):

        class BadDials(d.DialGroup):
            reason = d.StringDial('')

    with pytest.raises(DialsConfigurationError):

        class HistoryDials(d.DialGroup):
            x = d.IntegerDial(1)


# 2. encrypted tokens never leak through another dial


def test_token_cannot_be_read_through_a_json_dial():
    dials.set('billing.stripe_key', 'sk_live_x')
    token = DialValue.objects.get(key='billing.stripe_key').value
    with pytest.raises(ValidationError):
        dials.set('site.features', token)
    DialValue.objects.create(key='site.features', value=token)  # planted directly
    store.clear_local()
    assert SiteDials.features == {'beta': False}
    assert dials.describe('site.features').source == 'unreadable'


def test_removed_dial_tokens_are_masked_in_history(superuser_client):
    dials.set('billing.stripe_key', 'sk_live_x')
    change = DialChange.objects.get()
    DialChange.objects.filter(pk=change.pk).update(key='gone.secret')
    page = superuser_client.get(reverse('admin:django_dials_history')).content.decode()
    assert 'sk_live_x' not in page and '$dials_enc' not in page


# 3. shared mutable values


def test_mutating_a_returned_value_does_not_change_the_cached_or_default_value():
    SiteDials.features['injected'] = True
    assert 'injected' not in SiteDials.features
    KitchenSinkDials.choices.append('zzz')
    assert KitchenSinkDials.choices == ['a']
    dials.set('site.allowed_domains', ['a.com'])
    SiteDials.allowed_domains.append('evil.com')
    assert SiteDials.allowed_domains == ['a.com']


# 4. shadowed environment rows


def test_global_write_and_reset_hit_the_effective_env_row():
    with override_settings(DIALS_ENVIRONMENT='stage'):
        dials.set('billing.trial_days', 7, environment='stage')
        assert dials.set('billing.trial_days', 9)  # scoping is off: writes land on the effective row
        assert BillingDials.trial_days == 9
        assert set(DialValue.objects.filter(key='billing.trial_days').values_list('environment', flat=True)) == {
            'stage'
        }
        assert dials.reset('billing.trial_days')
        assert BillingDials.trial_days == 14


# 5. stale admin forms


def test_stale_form_does_not_revert_a_concurrent_change(superuser_client):
    alice_page = superuser_client.get(group_url('billing'))
    assert alice_page.status_code == 200
    dials.set('billing.trial_days', 30, user='bob')
    data = {**unchanged_post(BillingDials), 'rev__trial_days': '0', 'trial_days': '14'}
    response = superuser_client.post(group_url('billing'), data)
    assert response.status_code == 200
    assert 'Changed by bob' in response.content.decode()
    assert BillingDials.trial_days == 30


# 6. unreadable rows can be overwritten and reset


def test_unreadable_row_can_be_overwritten_and_reset(superuser_client, settings):
    from cryptography.fernet import Fernet

    dials.set('billing.stripe_key', 'sk_1')
    settings.DIALS_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    store.clear_local()
    assert dials.set('billing.stripe_key', 'sk_new')
    assert BillingDials.stripe_key == 'sk_new'
    DialValue.objects.filter(key='billing.trial_days').delete()
    DialValue.objects.create(key='billing.trial_days', value='garbage')
    store.clear_local()
    page = superuser_client.get(group_url('billing')).content.decode()
    assert 'reset__trial_days' in page and 'Unreadable' in page
    assert dials.reset('billing.trial_days')


def test_stored_non_list_in_list_dial_is_unreadable_not_a_crash():
    DialValue.objects.create(key='site.allowed_domains', value=5)
    store.clear_local()
    assert SiteDials.allowed_domains == ['example.com']


# 7. resets go through cross-dial validation, and before sets


def test_reset_is_validated_against_the_group(superuser_client):
    dials.set_many({'billing.trial_days': 70, 'billing.max_trial_days': 85})
    with pytest.raises(ValidationError, match='maximum trial'):
        dials.reset('billing.max_trial_days')  # default 60 < 70
    data = {**unchanged_post(BillingDials), 'trial_days': '80', 'reset__max_trial_days': 'on'}
    response = superuser_client.post(group_url('billing'), data)
    assert response.status_code == 200
    assert BillingDials.trial_days == 70 and BillingDials.max_trial_days == 85


# 8. untouched saves of nullable and text dials write nothing


class NullableDials(d.DialGroup):
    flag = d.BooleanDial(nullable=True)
    text = d.StringDial(nullable=True)
    picks = d.MultipleChoiceDial(nullable=True, choices=['a', 'b'])
    body = d.TextDial('line one\nline two')
    when = d.DateTimeDial(nullable=True)


def test_untouched_nullable_and_multiline_save_writes_nothing(superuser_client):
    dials.set('nullable.when', dt.datetime(2027, 1, 1, 9, 0, 0, 123456, tzinfo=dt.timezone.utc))
    data = unchanged_post(NullableDials)
    data['body'] = 'line one\r\nline two'  # what a browser submits
    assert superuser_client.post(group_url('nullable'), data).status_code == 302
    assert set(DialValue.objects.values_list('key', flat=True)) == {'nullable.when'}
    assert DialChange.objects.count() == 1


# 9. JSON in the admin


def test_json_form_accepts_empty_containers_and_does_not_double_decode():
    field = SiteDials.dial('features').formfield()
    assert field.clean('{}') == {}
    assert field.clean('[]') == []
    assert field.clean('"123"') == '123'
    assert SiteDials.dial('features').clean('"x"') == '"x"'  # a str given to the API is a JSON string
    assert SiteDials.dial('features').parse_string('{"a": 1}') == {'a': 1}


# 10. non-finite numbers


@pytest.mark.parametrize(
    ('key', 'raw'),
    [
        ('kitchen_sink.ratio', 'nan'),
        ('kitchen_sink.ratio', 'inf'),
        ('kitchen_sink.amount', 'NaN'),
        ('kitchen_sink.amount', 'Infinity'),
    ],
)
def test_non_finite_numbers_rejected(key, raw):
    with pytest.raises(ValidationError):
        dials.set(key, raw)


# 11. signals


def test_signal_receivers_are_robust_and_get_python_values():
    received = []

    def bad(**kwargs):
        raise RuntimeError('boom')

    def good(**kwargs):
        received.append((kwargs['old_value'], kwargs['new_value'], kwargs['environment']))

    dial_changed.connect(bad)
    dial_changed.connect(good)
    try:
        dials.set('billing.launch_at', '2027-01-01T09:00:00+00:00', environment='prod')
        dials.reset('billing.launch_at', environment='prod')
    finally:
        dial_changed.disconnect(bad)
        dial_changed.disconnect(good)
    launch = dt.datetime(2027, 1, 1, 9, tzinfo=dt.timezone.utc)
    assert received == [(None, launch, 'prod'), (launch, None, 'prod')]


# 14, 15, 16: refresh, environment names, timezones


def test_refresh_sees_rows_written_outside_the_api():
    assert BillingDials.trial_days == 14
    DialValue.objects.create(key='billing.trial_days', value=99)
    dials.refresh()
    assert BillingDials.trial_days == 99


def test_environment_names_are_normalised_everywhere():
    dial = d.IntegerDial(1, env_defaults={'Prod': 2})
    assert dial.get_default('prod') == 2
    dials.set('billing.trial_days', 5, environment='Prod ')
    assert DialValue.objects.get(key='billing.trial_days').environment == 'prod'


def test_naive_datetime_uses_the_default_timezone_not_the_active_one():
    try:
        timezone.activate('Asia/Karachi')
        value = BillingDials.dial('launch_at').clean('2027-01-01T09:00:00')
    finally:
        timezone.deactivate()
    expected = dt.datetime(2027, 1, 1, 9).replace(tzinfo=timezone.get_default_timezone())
    assert value == expected and value.tzinfo.key == timezone.get_default_timezone().key


# Low items that were fixed


def test_reset_respects_locks(monkeypatch):
    dials.set('billing.trial_days', 21)
    monkeypatch.setenv('DIALS_BILLING__TRIAL_DAYS', '45')
    store.clear_local()
    with pytest.raises(DialLockedError):
        dials.reset('billing.trial_days')
    assert DialValue.objects.filter(key='billing.trial_days').exists()


def test_export_honours_group_view_permission(client):
    dials.set('billing.trial_days', 21)
    dials.set('site.banner', 'hi')
    BillingDials._meta.view_permission = BillingDials._meta.change_permission = 'auth.add_user'
    try:
        user = User.objects.create_user('viewer', password='pw', is_staff=True)
        for codename in ('view_dialvalue', 'export_dialvalue'):
            user.user_permissions.add(Permission.objects.get(codename=codename))
        client.force_login(user)
        data = client.get(reverse('admin:django_dials_export')).json()
        assert data['values'] == {'site.banner': 'hi'}
    finally:
        BillingDials._meta.view_permission = BillingDials._meta.change_permission = None


def test_set_returns_whether_anything_changed_and_cannot_force_an_action():
    assert dials.set('billing.trial_days', 21) is True
    assert dials.set('billing.trial_days', 21) is False
    with pytest.raises(TypeError):
        dials.set('billing.trial_days', 22, action='rollback')


def test_unknown_dial_error_message_has_no_stray_quotes():
    from django.core.management import CommandError

    with pytest.raises(CommandError, match="^No dial registered as 'billing.nope'.$"):
        call_command('dials', 'get', 'billing.nope', stdout=StringIO())


def test_secret_key_fallbacks_still_decrypt(settings):
    settings.DIALS_ENCRYPTION_KEYS = []
    store.clear_local()
    dials.set('billing.stripe_key', 'sk_1')
    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = 'rotated', [settings.SECRET_KEY]
    store.clear_local()
    assert BillingDials.stripe_key == 'sk_1'


def test_public_api_exports():
    for name in ('DialState', 'dial_changed', 'DialsError', 'DialLockedError', 'UnknownDialError'):
        assert getattr(d, name) is not None
    assert json.loads(json.dumps(d.__all__))  # importable list
