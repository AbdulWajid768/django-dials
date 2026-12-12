import datetime as dt
from decimal import Decimal

from django.core.exceptions import ValidationError

import django_dials as d


class BillingDials(d.DialGroup):
    """Plans, trials and pricing."""

    trial_days = d.IntegerDial(
        14, min_value=1, max_value=90, env_defaults={'prod': 30}, help_text='Length of free trial.'
    )
    max_trial_days = d.IntegerDial(60, min_value=1)
    price = d.DecimalDial(Decimal('9.99'), max_digits=6, decimal_places=2)
    currency = d.ChoiceDial('usd', choices=[('usd', 'US dollar'), ('eur', 'Euro')])
    stripe_key = d.SecretDial()
    launch_at = d.DateTimeDial(nullable=True)
    grace = d.DurationDial(dt.timedelta(days=3))

    class Meta:
        order = 1
        sections = [('Trial', ['trial_days', 'max_trial_days']), ('Pricing', ['price', 'currency'])]

    @classmethod
    def clean(cls, values):
        if values['trial_days'] > values['max_trial_days']:
            raise ValidationError('Trial cannot be longer than the maximum trial.')


class SiteDials(d.DialGroup):
    maintenance = d.BooleanDial(False)
    banner = d.TextDial('')
    allowed_domains = d.ListDial(['example.com'], item=d.StringDial(''))
    features = d.JSONDial({'beta': False})
    support_email = d.EmailDial('help@example.com')


class KitchenSinkDials(d.DialGroup):
    """One of every built-in type, so admin rendering is covered."""

    flag = d.BooleanDial(True)
    count = d.IntegerDial(1)
    ratio = d.FloatDial(0.5)
    amount = d.DecimalDial(Decimal('1.00'))
    name = d.StringDial('x')
    body = d.TextDial('')
    email = d.EmailDial('a@example.com')
    url = d.URLDial('https://example.com')
    color = d.ColorDial('#ffffff')
    token = d.SecretDial()
    choice = d.ChoiceDial('a', choices=['a', 'b'])
    choices = d.MultipleChoiceDial(['a'], choices=['a', 'b'])
    day = d.DateDial(dt.date(2027, 1, 1))
    moment = d.DateTimeDial(nullable=True)
    at = d.TimeDial(dt.time(8, 0))
    wait = d.DurationDial(dt.timedelta(minutes=5))
    blob = d.JSONDial({'a': 1})
    items = d.ListDial(['a'])
