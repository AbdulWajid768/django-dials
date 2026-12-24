# Getting started

## 1. Install

```bash
pip install "django-dials[encryption]"
```

The `encryption` extra pulls in `cryptography`, needed for `SecretDial` and `encrypted=True`. Leave it out if you
will never store secrets.

Requires Python 3.10+ and Django 4.2+. CI runs the test suite on Django 4.2, 5.1, 5.2, 6.0 and 6.1, with Python versions
from 3.10 to 3.14.
Any database Django supports works.

## 2. Configure

```python
# settings.py
INSTALLED_APPS = [
    ...,
    'django_dials',
]

ENVIRONMENT = 'prod'  # or DIALS_ENVIRONMENT; see environments.md. Optional.
DIALS_ENCRYPTION_KEYS = [os.environ['DIALS_KEY']]  # only if you store secrets; see encryption.md

CACHES = {'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache', 'LOCATION': 'redis://...'}}
```

The cache matters: django-dials uses it to tell every worker process that a value changed. Any shared backend works
(Redis, Memcached, the database cache). With a per-process cache such as LocMem, each process notices changes only
after its own next write, and a system check warns you outside `DEBUG`.

```bash
python manage.py migrate
```

## 3. Declare dials

Create `dials.py` in any installed app. It is found automatically, like `admin.py`.

```python
# billing/dials.py
from decimal import Decimal

from django.core.exceptions import ValidationError

import django_dials as d


class BillingDials(d.DialGroup):
    """Trials, pricing and payment provider credentials."""

    trial_days = d.IntegerDial(14, min_value=1, max_value=90, env_defaults={'prod': 30})
    max_trial_days = d.IntegerDial(60)
    monthly_price = d.DecimalDial(Decimal('9.99'), max_digits=6, decimal_places=2)
    currency = d.ChoiceDial('usd', choices=[('usd', 'US dollar'), ('eur', 'Euro')])
    stripe_secret_key = d.SecretDial()  # encrypted at rest, masked in the admin

    class Meta:
        require_reason = True
        sections = [('Trial', ['trial_days', 'max_trial_days']), ('Pricing', ['monthly_price', 'currency'])]

    @classmethod
    def clean(cls, values):
        if values['trial_days'] > values['max_trial_days']:
            raise ValidationError('The trial cannot be longer than the maximum trial.')
```

Each class is a **group** with a namespace (`billing`, from the class name with the `Dials` suffix dropped; set
`Meta.namespace` to choose). Each attribute is a **dial** whose key is `billing.trial_days`.

Run `python manage.py check`: it validates every default and every override before the app starts.

## 4. Read

```python
from billing.dials import BillingDials

if days_since_signup > BillingDials.trial_days:  # an int, typed for your editor
    ...
```

Reading a dial costs no query and no cache call after the first read in a process. See
[Reading and writing](reading-and-writing.md) for the dynamic `dials` accessor, templates and async.

## 5. Change

Open **Dials** in the Django admin, or:

```python
from django_dials import dials

dials.set('billing.trial_days', 21, user=request.user, reason='Holiday promo')
```

Every change is recorded with who, when, old value, new value and reason, and takes effect in every worker within a
second.

## Next

- [Defining dials](defining-dials.md) for every type and option.
- [Environments](environments.md) if you deploy the same code to several environments.
- [Migrating from django-constance](migrating-from-constance.md) if you have one.
