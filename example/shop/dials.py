import datetime as dt
from decimal import Decimal

from django.core.exceptions import ValidationError

import django_dials as d


class GeneralDials(d.DialGroup):
    """Site-wide switches and branding."""

    site_name = d.StringDial('Acme Shop', max_length=60)
    maintenance_mode = d.BooleanDial(False, help_text='Show the maintenance page to everyone except staff.')
    banner = d.TextDial('', help_text='Shown at the top of every page. Leave empty to hide.')
    brand_color = d.ColorDial('#3b6cf6')
    support_email = d.EmailDial('support@example.com')

    class Meta:
        order = 1


class BillingDials(d.DialGroup):
    """Trials, pricing and payment provider credentials."""

    trial_days = d.IntegerDial(
        14, min_value=1, max_value=90, env_defaults={'prod': 30}, help_text='Length of the free trial in days.'
    )
    max_trial_days = d.IntegerDial(60, min_value=1)
    monthly_price = d.DecimalDial(Decimal('9.99'), max_digits=6, decimal_places=2)
    currency = d.ChoiceDial('usd', choices=[('usd', 'US dollar'), ('eur', 'Euro'), ('gbp', 'Pound sterling')])
    stripe_secret_key = d.SecretDial(help_text='Encrypted at rest. Never shown again after saving.')
    price_change_at = d.DateTimeDial(nullable=True, help_text='When the new price takes effect.')

    class Meta:
        order = 2
        require_reason = True
        sections = [
            ('Trial', ['trial_days', 'max_trial_days']),
            ('Pricing', ['monthly_price', 'currency', 'price_change_at']),
            ('Provider', ['stripe_secret_key']),
        ]

    @classmethod
    def clean(cls, values):
        if values['trial_days'] > values['max_trial_days']:
            raise ValidationError('The trial cannot be longer than the maximum trial.')


class NotificationDials(d.DialGroup):
    """Email and push delivery."""

    digest_time = d.TimeDial(dt.time(8, 0), help_text='Local time the daily digest is sent.')
    channels = d.MultipleChoiceDial(['email'], choices=[('email', 'Email'), ('push', 'Push'), ('sms', 'SMS')])
    retry_delay = d.DurationDial(dt.timedelta(minutes=5))
    max_retries = d.IntegerDial(3, min_value=0, max_value=10)

    class Meta:
        order = 3


class IntegrationDials(d.DialGroup):
    """Third-party services."""

    webhook_url = d.URLDial('https://hooks.example.com/orders')
    allowed_domains = d.ListDial(['example.com'], help_text='One domain per line.')
    feature_config = d.JSONDial({'checkout_v2': False, 'search': {'provider': 'db'}})
    launch_date = d.DateDial(dt.date(2027, 3, 1))

    class Meta:
        order = 4
