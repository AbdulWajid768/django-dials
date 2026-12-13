"""The django-constance migration toolkit: generator, compat shim, importer."""

import datetime as dt
import sys
import types
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.test.utils import override_settings

import django_dials as d
from django_dials import dials
from django_dials.compat.constance import (
    config,
    dial_name,
    generate_dials_module,
    override_config,
    resolve_key,
)
from django_dials.exceptions import UnknownDialError
from django_dials.models import DialChange
from django_dials.registry import registry
from tests.testapp.dials import BillingDials, SiteDials

pytestmark = pytest.mark.django_db(transaction=True)

CONFIG = {
    'TRIAL_DAYS': (14, 'Trial length'),
    'SITE_NAME': ('Acme', 'Name'),
    'STRIPE_SECRET': ('', 'Key'),
    'LAUNCH_AT': (dt.datetime(2027, 1, 1), 'When', dt.datetime),
    'PRICE': (Decimal('9.99'), 'Price'),
    'THEME': ('light', 'Theme', 'theme_choice'),
    'NOTES': ('a\nb', 'multi', 'text'),
    'CONTACT': ('a@b.c', 'contact', 'email'),
    'CLASS': (1, 'keyword'),
    'MYSTERY': ('x', 'unknown field', 'nope'),
}
FIELDSETS = {'General': ('TRIAL_DAYS', 'SITE_NAME', 'CLASS'), 'Payments': {'fields': ('STRIPE_SECRET', 'PRICE')}}
ADDITIONAL = {
    'theme_choice': ['django.forms.fields.ChoiceField', {'choices': (('light', 'Light'), ('dark', 'Dark'))}],
    'text': ['django.forms.CharField', {'widget': 'django.forms.Textarea'}],
    'email': ['django.forms.EmailField'],
}


def test_dial_name_normalises_and_avoids_reserved_names():
    assert dial_name('TRIAL_DAYS') == 'trial_days'
    assert dial_name('WEIRD-key 1') == 'weird_key_1'
    assert dial_name('CLASS') == 'class_value'
    assert dial_name('REASON') == 'reason_value'
    assert dial_name('1ST') == 'v_1st'


def test_generated_module_is_importable_and_typed():
    source = generate_dials_module(CONFIG, FIELDSETS, ADDITIONAL)
    module = types.ModuleType('generated_dials')
    try:
        exec(compile(source, 'generated_dials.py', 'exec'), module.__dict__)  # noqa: S102
        general, billing, other = module.GeneralDials, module.PaymentsDials, module.OtherDials
        assert general._meta.namespace == 'general' and general.trial_days == 14
        assert isinstance(general.dial('class_value'), d.IntegerDial)
        assert isinstance(billing.dial('stripe_secret'), d.SecretDial) and billing.dial('stripe_secret').encrypted
        assert billing.price == Decimal('9.99')
        assert isinstance(other.dial('launch_at'), d.DateTimeDial)
        assert other.dial('theme').choices == [('light', 'Light'), ('dark', 'Dark')]
        assert isinstance(other.dial('notes'), d.TextDial)
        assert isinstance(other.dial('contact'), d.EmailDial)
        assert isinstance(other.dial('mystery'), d.StringDial)
        assert 'TODO' in source and 'nope' in source
        assert '--map CLASS=general.class_value' in source
    finally:
        for group in list(registry.groups()):
            if group.__module__ == 'generated_dials':
                registry.unregister(group)


def test_from_constance_command(tmp_path):
    with override_settings(
        CONSTANCE_CONFIG=CONFIG, CONSTANCE_CONFIG_FIELDSETS=FIELDSETS, CONSTANCE_ADDITIONAL_FIELDS=ADDITIONAL
    ):
        out = StringIO()
        call_command('dials', 'from-constance', stdout=out)
        assert 'class GeneralDials(d.DialGroup):' in out.getvalue()
        target = tmp_path / 'dials.py'
        call_command('dials', 'from-constance', '--output', str(target), stdout=StringIO())
        assert 'class PaymentsDials' in target.read_text()
    with pytest.raises(CommandError, match='CONSTANCE_CONFIG'):
        call_command('dials', 'from-constance', stdout=StringIO())


def test_compat_config_reads_and_writes_by_constance_key():
    assert config.TRIAL_DAYS == 14
    assert config.trial_days == 14
    config.TRIAL_DAYS = 21
    assert BillingDials.trial_days == 21
    assert DialChange.objects.get().source == 'compat'
    assert 'TRIAL_DAYS' in dir(config)
    with pytest.raises(UnknownDialError, match='No dial is named'):
        config.NOPE  # noqa: B018
    with pytest.raises(AttributeError):
        config._private  # noqa: B018


def test_compat_rejects_ambiguous_keys():
    class ExtraDials(d.DialGroup):
        banner = d.StringDial('other')

    try:
        with pytest.raises(UnknownDialError, match='ambiguous'):
            resolve_key('BANNER')
    finally:
        registry.unregister(ExtraDials)
    assert resolve_key('BANNER') == 'site.banner'


def test_override_config_mirrors_constance():
    with override_config(TRIAL_DAYS=3, MAINTENANCE=True):
        assert BillingDials.trial_days == 3 and SiteDials.maintenance is True
    assert BillingDials.trial_days == 14

    @override_config(TRIAL_DAYS=5)
    def inner():
        return config.TRIAL_DAYS

    assert inner() == 5


def test_import_constance_through_installed_package(monkeypatch):
    """With constance importable, values are read through its own config object, whatever the backend."""
    fake = types.ModuleType('constance')
    fake.config = types.SimpleNamespace(TRIAL_DAYS=42, BANNER='hello', UNKNOWN='x', MAINTENANCE=False)
    fake.settings = types.SimpleNamespace(
        CONFIG={'TRIAL_DAYS': (14, ''), 'BANNER': ('', ''), 'UNKNOWN': ('', ''), 'MAINTENANCE': (False, '')}
    )
    monkeypatch.setitem(sys.modules, 'constance', fake)
    out, err = StringIO(), StringIO()
    call_command(
        'dials',
        'import-constance',
        '--source',
        'installed',
        '--map',
        'UNKNOWN=site.support_email',
        '--dry-run',
        stdout=out,
        stderr=err,
    )
    assert BillingDials.trial_days == 14 and 'Would import 3' in out.getvalue()
    call_command('dials', 'import-constance', '--source', 'installed', stdout=out, stderr=err)
    assert BillingDials.trial_days == 42 and SiteDials.banner == 'hello'
    assert 'No dial for constance key UNKNOWN' in err.getvalue()
    assert DialChange.objects.filter(source='import', action='import').count() == 2  # MAINTENANCE equals the default


def test_import_constance_skips_ambiguous_names_unless_mapped(monkeypatch):
    fake = types.ModuleType('constance')
    fake.config = types.SimpleNamespace(FLAG=False, BODY='text')  # flag/body exist in two test groups
    fake.settings = types.SimpleNamespace(CONFIG={'FLAG': (True, ''), 'BODY': ('', '')})
    monkeypatch.setitem(sys.modules, 'constance', fake)
    out, err = StringIO(), StringIO()
    call_command(
        'dials', 'import-constance', '--source', 'installed', '--map', 'BODY=nullable.body', stdout=out, stderr=err
    )
    assert 'Constance key FLAG matches' in err.getvalue() and '--map FLAG=' in err.getvalue()
    assert dials['nullable.body'] == 'text'
    assert not DialChange.objects.filter(key__endswith='.flag').exists()


def test_auto_source_ignores_an_uninstalled_constance_package(monkeypatch):
    fake = types.ModuleType('constance')
    fake.config = types.SimpleNamespace(TRIAL_DAYS=42)
    fake.settings = types.SimpleNamespace(CONFIG={'TRIAL_DAYS': (14, '')})
    monkeypatch.setitem(sys.modules, 'constance', fake)  # importable, but not in INSTALLED_APPS
    with pytest.raises(CommandError, match='Could not read'):
        call_command('dials', 'import-constance', stdout=StringIO())


def test_generator_edge_cases():
    source = generate_dials_module(
        {'API_TOKEN': ('abc', 'has a default'), 'X': (1, '')}, {'History': ('API_TOKEN', 'MISSING'), 'Other': ('X',)}
    )
    assert "namespace = 'group_history'" in source
    assert "TODO: the fieldset lists 'MISSING'" in source
    assert "TODO: was a plain string in constance; now encrypted at rest; the default 'abc' was dropped" in source


def test_context_processor_and_cached_resolution():
    from django_dials.compat.constance import context_processor, keys_by_name

    assert context_processor(None)['config'].TRIAL_DAYS == 14
    first = keys_by_name()
    assert keys_by_name() is first

    class TempDials(d.DialGroup):
        zzz = d.IntegerDial(1)

    try:
        assert keys_by_name() is not first and resolve_key('ZZZ') == 'temp.zzz'
    finally:
        registry.unregister(TempDials)


def test_import_constance_table_source_without_package(monkeypatch):
    monkeypatch.setitem(sys.modules, 'constance', None)  # import fails
    with pytest.raises(CommandError, match='not installed'):
        call_command('dials', 'import-constance', '--source', 'installed', stdout=StringIO())
    with pytest.raises(CommandError, match='Could not read'):
        call_command('dials', 'import-constance', stdout=StringIO())  # auto -> table, table missing
