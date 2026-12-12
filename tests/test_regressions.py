"""Regression tests for review findings: no-op saves, permissions, atomic writes, async, rotation, constance."""

import asyncio
import json
from io import StringIO

import pytest
from django import forms
from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.urls import reverse

from django_dials import dials
from django_dials.forms import DialGroupForm
from django_dials.models import DialChange, DialValue
from django_dials.registry import registry
from django_dials.store import store
from tests.testapp.dials import BillingDials, KitchenSinkDials, SiteDials


def unchanged_post(group):
    """POST data a browser would send for an untouched group page."""
    states = store.describe_many(d.key for d in group._meta.dials.values())
    form = DialGroupForm(group, states)
    data = {}
    for name, field in form.fields.items():
        if name.startswith('reset__') or name == 'reason':
            continue
        value = form[name].value()
        if isinstance(field, forms.BooleanField):
            if value:
                data[name] = 'on'
        elif isinstance(value, list | tuple):
            data[name] = [str(v) for v in value]
        else:
            data[name] = '' if value is None else field.widget.format_value(value) or ''
    return data


@pytest.fixture
def superuser_client(client):
    client.force_login(User.objects.create_superuser('root', 'root@example.com', 'pw'))
    return client


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('group', [SiteDials, KitchenSinkDials, BillingDials])
def test_unchanged_save_writes_nothing(superuser_client, group):
    url = reverse('admin:django_dials_group', args=[group._meta.namespace])
    response = superuser_client.post(url, unchanged_post(group))
    assert response.status_code == 302, response.content.decode()[:2000]
    assert not DialValue.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_unchanged_save_keeps_datetime_with_seconds(superuser_client):
    dials.set('kitchen_sink.moment', '2027-01-01T09:15:42+00:00')
    url = reverse('admin:django_dials_group', args=['kitchen_sink'])
    assert superuser_client.post(url, unchanged_post(KitchenSinkDials)).status_code == 302
    assert DialChange.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_dashboard_and_history_need_permission(client):
    user = User.objects.create_user('nobody', password='pw', is_staff=True)
    client.force_login(user)
    assert client.get(reverse('admin:django_dials_dialvalue_changelist')).status_code == 403
    assert client.get(reverse('admin:django_dials_history')).status_code == 403


@pytest.mark.django_db(transaction=True)
def test_recent_changes_hidden_for_groups_user_cannot_view(client):
    dials.set('billing.stripe_key', 'sk_1', user='alice')
    dials.set('site.banner', 'hello', user='alice')
    BillingDials._meta.view_permission = BillingDials._meta.change_permission = 'auth.add_user'
    try:
        user = User.objects.create_user('viewer', password='pw', is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename='view_dialvalue'))
        client.force_login(user)
        dashboard = client.get(reverse('admin:django_dials_dialvalue_changelist')).content.decode()
        history = client.get(reverse('admin:django_dials_history')).content.decode()
        for page in (dashboard, history):
            assert 'site.banner' in page and 'billing.' not in page
    finally:
        BillingDials._meta.view_permission = BillingDials._meta.change_permission = None


# Plain django_db (atomic, rolled back) and no autouse reset: what users of TestCase get.
@pytest.mark.django_db
@pytest.mark.keep_dials_state
def test_write_visible_inside_open_transaction_1():
    assert connection.in_atomic_block
    dials.set('billing.trial_days', 21)
    assert BillingDials.trial_days == 21
    dials.reset('billing.trial_days')
    assert BillingDials.trial_days == 14
    dials.set('billing.trial_days', 22)
    assert dials.billing.trial_days == 22


@pytest.mark.django_db
@pytest.mark.keep_dials_state
def test_write_visible_inside_open_transaction_2_rolled_back():
    assert BillingDials.trial_days == 14


class AtomicTestCaseTests(TestCase):
    def test_set_then_read(self):
        dials.set('site.maintenance', True)
        self.assertIs(SiteDials.maintenance, True)

    def test_previous_test_rolled_back(self):
        self.assertIs(SiteDials.maintenance, False)


@pytest.mark.django_db(transaction=True)
def test_async_read_runs_query_on_worker_thread():
    dials.set('billing.trial_days', 21)
    cache.clear()
    store.clear_local()

    async def read():
        return BillingDials.trial_days

    assert asyncio.run(read()) == 21


@pytest.mark.django_db(transaction=True)
def test_restore_secret_after_rotation_and_old_key_dropped(settings):
    from cryptography.fernet import Fernet

    old_key = settings.DIALS_ENCRYPTION_KEYS[0]
    dials.set('billing.stripe_key', 'sk_1')
    dials.set('billing.stripe_key', 'sk_2')
    first = DialChange.objects.order_by('pk').first()
    settings.DIALS_ENCRYPTION_KEYS = [Fernet.generate_key().decode(), old_key]
    call_command('dials', 'rotate-keys', stdout=StringIO())
    settings.DIALS_ENCRYPTION_KEYS = settings.DIALS_ENCRYPTION_KEYS[:1]
    store.rollback(first.pk)
    assert BillingDials.stripe_key == 'sk_1'


@pytest.mark.django_db(transaction=True)
def test_import_constance_database_table():
    with connection.cursor() as cursor:
        cursor.execute('CREATE TABLE constance_constance (id integer primary key, "key" varchar(255), value text)')
        rows = [
            ('cfg_TRIAL_DAYS', {'__type__': 'default', '__value__': 30}),
            ('cfg_PRICE', {'__type__': 'decimal', '__value__': '12.50'}),
            ('cfg_GRACE', {'__type__': 'timedelta', '__value__': 172800.0}),
            ('cfg_LAUNCH', {'__type__': 'datetime', '__value__': '2027-01-01T09:00:00+00:00'}),
            ('cfg_STRIPE_KEY', {'__type__': 'default', '__value__': 'sk_live_x'}),
            ('cfg_UNMAPPED', {'__type__': 'default', '__value__': 1}),
        ]
        for i, (key, value) in enumerate(rows, 1):
            cursor.execute('INSERT INTO constance_constance VALUES (%s, %s, %s)', [i, key, json.dumps(value)])
    try:
        out = StringIO()
        call_command(
            'dials',
            'import-constance',
            '--prefix',
            'cfg_',
            '--map',
            'LAUNCH=billing.launch_at',
            stdout=out,
            stderr=StringIO(),
        )
        assert 'sk_live_x' not in out.getvalue()
        assert BillingDials.trial_days == 30
        assert str(BillingDials.price) == '12.50'
        assert BillingDials.grace.days == 2
        assert BillingDials.launch_at.year == 2027
        assert BillingDials.stripe_key == 'sk_live_x'
        assert not registry.has_dial('unmapped')
    finally:
        with connection.cursor() as cursor:
            cursor.execute('DROP TABLE constance_constance')
