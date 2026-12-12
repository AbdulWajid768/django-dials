import json
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from django_dials.models import DialChange, DialValue
from tests.testapp.dials import BillingDials, SiteDials

pytestmark = pytest.mark.django_db(transaction=True)


def run(*args):
    out = StringIO()
    call_command('dials', *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def test_set_get_reset():
    run('set', 'billing.trial_days', '21', '--reason', 'ops', '--by', 'deploy-bot')
    assert BillingDials.trial_days == 21
    assert DialChange.objects.get().changed_by_repr == 'deploy-bot'
    assert run('get', 'billing.trial_days').strip() == '21'
    run('reset', 'billing.trial_days')
    assert BillingDials.trial_days == 14


def test_set_parses_types():
    run('set', 'site.maintenance', 'yes')
    run('set', 'site.allowed_domains', '["a.com", "b.com"]')
    assert SiteDials.maintenance is True
    assert SiteDials.allowed_domains == ['a.com', 'b.com']


def test_invalid_value():
    with pytest.raises(CommandError):
        run('set', 'billing.trial_days', '900')
    with pytest.raises(CommandError):
        run('get', 'billing.nope')


def test_list_marks_modified():
    run('set', 'billing.trial_days', '21')
    out = run('list', 'billing.', '--modified')
    assert 'billing.trial_days' in out and 'billing.price' not in out


def test_export_import_roundtrip(tmp_path):
    run('set', 'billing.trial_days', '21')
    run('set', 'billing.stripe_key', 'sk_1')
    data = json.loads(run('export'))
    assert 'billing.stripe_key' not in data['values']
    DialValue.objects.all().delete()
    path = tmp_path / 'dials.json'
    path.write_text(json.dumps(data))
    run('import', str(path))
    assert BillingDials.trial_days == 21


def test_prune():
    DialValue.objects.create(key='gone.dial', value=1)
    assert 'Would delete gone.dial' in run('prune')
    run('prune', '--yes')
    assert not DialValue.objects.filter(key='gone.dial').exists()


def test_rotate_keys(settings):
    from cryptography.fernet import Fernet

    run('set', 'billing.stripe_key', 'sk_1')
    settings.DIALS_ENCRYPTION_KEYS = [Fernet.generate_key().decode(), *settings.DIALS_ENCRYPTION_KEYS]
    assert 'Re-encrypted 1' in run('rotate-keys')
    settings.DIALS_ENCRYPTION_KEYS = settings.DIALS_ENCRYPTION_KEYS[:1]
    assert BillingDials.stripe_key == 'sk_1'
