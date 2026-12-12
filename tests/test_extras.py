import asyncio

import pytest
from django.template import Context, Template

import django_dials as d
from django_dials import dials
from django_dials.registry import registry
from tests.testapp.dials import BillingDials

pytestmark = pytest.mark.django_db(transaction=True)


def test_abstract_group_inheritance():
    class Base(d.DialGroup):
        enabled = d.BooleanDial(False)

        class Meta:
            abstract = True

    class AlphaDials(Base):
        limit = d.IntegerDial(5)

    class BetaDials(Base):
        pass

    try:
        assert registry.has_dial('alpha.enabled') and registry.has_dial('beta.enabled')
        assert not registry.has_dial('base.enabled')
        assert AlphaDials.dial('enabled') is not BetaDials.dial('enabled')
        dials.set('alpha.enabled', True)
        assert AlphaDials.enabled is True and BetaDials.enabled is False
        assert list(AlphaDials._meta.dials) == ['enabled', 'limit']
    finally:
        registry.unregister(AlphaDials)
        registry.unregister(BetaDials)


def test_template_tag_and_context_processor():
    dials.set('billing.trial_days', 21)
    rendered = Template('{% load dials %}{% dial "billing.trial_days" as days %}{{ days }}').render(Context())
    assert rendered == '21'
    from django_dials.context_processors import dials_context

    assert Template('{{ dials.billing.trial_days }}').render(Context(dials_context(None))) == '21'


def test_read_inside_event_loop():
    dials.set('billing.trial_days', 21)
    from django_dials.store import store

    store.clear_local()

    async def read():
        return BillingDials.trial_days

    assert asyncio.run(read()) == 21
