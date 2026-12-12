import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse

from django_dials.models import DialChange, DialValue
from tests.testapp.dials import BillingDials

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def admin_client(client):
    user = User.objects.create_superuser('root', 'root@example.com', 'pw')
    client.force_login(user)
    return client


def group_url(ns='billing'):
    return reverse('admin:django_dials_group', args=[ns])


def billing_post(**overrides):
    data = {
        'trial_days': '14',
        'max_trial_days': '60',
        'price': '9.99',
        'currency': 'usd',
        'stripe_key': '',
        'launch_at': '',
        'grace': '3 00:00:00',
        'reason': '',
    }
    data.update(overrides)
    return data


def test_dashboard_lists_groups(admin_client):
    response = admin_client.get(reverse('admin:django_dials_dialvalue_changelist'))
    assert response.status_code == 200
    content = response.content.decode()
    assert 'Billing' in content and 'Site' in content


def test_search(admin_client):
    response = admin_client.get(reverse('admin:django_dials_dialvalue_changelist'), {'q': 'trial'})
    content = response.content.decode()
    assert 'billing.trial_days' in content and 'site.banner' not in content


def test_group_page_renders(admin_client):
    response = admin_client.get(group_url())
    assert response.status_code == 200
    content = response.content.decode()
    assert 'Trial' in content and 'Pricing' in content and 'billing.stripe_key' in content


def test_saving_only_writes_changed_values(admin_client):
    response = admin_client.post(group_url(), billing_post(trial_days='21', reason='promo'))
    assert response.status_code == 302
    assert list(DialValue.objects.values_list('key', flat=True)) == ['billing.trial_days']
    change = DialChange.objects.get()
    assert change.changed_by_repr == 'root' and change.reason == 'promo' and change.source == 'admin'
    assert BillingDials.trial_days == 21
    page = admin_client.get(group_url()).content.decode()
    assert 'by <strong>root</strong>' in page


def test_validation_errors_shown(admin_client):
    response = admin_client.post(group_url(), billing_post(trial_days='500'))
    assert response.status_code == 200
    assert not DialValue.objects.exists()


def test_cross_field_error_shown(admin_client):
    response = admin_client.post(group_url(), billing_post(trial_days='80'))
    assert response.status_code == 200
    assert 'maximum trial' in response.content.decode()


def test_blank_secret_keeps_value(admin_client):
    admin_client.post(group_url(), billing_post(stripe_key='sk_1'))
    admin_client.post(group_url(), billing_post(stripe_key='', trial_days='20'))
    assert BillingDials.stripe_key == 'sk_1'
    assert 'sk_1' not in admin_client.get(group_url()).content.decode()


def test_reset_checkbox(admin_client):
    admin_client.post(group_url(), billing_post(trial_days='21'))
    admin_client.post(group_url(), billing_post(trial_days='21', reset__trial_days='on'))
    assert BillingDials.trial_days == 14
    assert not DialValue.objects.exists()


def test_history_and_rollback(admin_client):
    admin_client.post(group_url(), billing_post(trial_days='21'))
    admin_client.post(group_url(), billing_post(trial_days='28'))
    history = admin_client.get(reverse('admin:django_dials_history'), {'key': 'billing.'})
    assert 'billing.trial_days' in history.content.decode()
    first = DialChange.objects.order_by('pk').first()
    admin_client.post(reverse('admin:django_dials_rollback', args=[first.pk]))
    assert BillingDials.trial_days == 21


def test_require_reason(admin_client, settings):
    BillingDials._meta.require_reason = True
    try:
        response = admin_client.post(group_url(), billing_post(trial_days='21'))
        assert response.status_code == 200
        assert not DialValue.objects.exists()
    finally:
        BillingDials._meta.require_reason = False


def test_view_only_user_cannot_change(client):
    user = User.objects.create_user('viewer', password='pw', is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename='view_dialvalue'))
    client.force_login(user)
    assert client.get(group_url()).status_code == 200
    assert client.post(group_url(), billing_post(trial_days='21')).status_code == 403


def test_staff_without_permission_is_denied(client):
    user = User.objects.create_user('nobody', password='pw', is_staff=True)
    client.force_login(user)
    assert client.get(group_url()).status_code == 403


def test_export(admin_client):
    admin_client.post(group_url(), billing_post(trial_days='21', stripe_key='sk_1'))
    data = admin_client.get(reverse('admin:django_dials_export')).json()
    assert data['values'] == {'billing.trial_days': 21}
    assert data['skipped_secrets'] == ['billing.stripe_key']


@pytest.mark.parametrize('namespace', ['billing', 'site', 'kitchen_sink'])
def test_every_group_page_renders(admin_client, namespace):
    assert admin_client.get(group_url(namespace)).status_code == 200


def test_every_dial_type_builds_a_form_field():
    from django_dials.registry import registry

    for dial in registry.dials():
        field = dial.formfield()
        field.widget.render(dial.name, dial.to_form_initial(dial.get_default()))
