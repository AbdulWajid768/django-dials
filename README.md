# django-dials

Typed, cached and audited runtime settings for Django.

django-dials is for the values you want to change without a deploy: trial length, feature switches, banner text,
rate limits, provider keys. You declare them in code as typed classes, edit them in a grouped admin, and read them
from memory. Every change records who, when, what and why, and reaches every worker within a second.

```python
# billing/dials.py
import django_dials as d


class BillingDials(d.DialGroup):
    trial_days = d.IntegerDial(14, min_value=1, max_value=90, env_defaults={'prod': 30})
    currency = d.ChoiceDial('usd', choices=['usd', 'eur'])
    stripe_secret_key = d.SecretDial()  # encrypted at rest, masked in the admin
```

```python
from billing.dials import BillingDials
from django_dials import dials

BillingDials.trial_days  # 30 in prod, typed as int, no query
dials.set('billing.trial_days', 21, user=request.user, reason='Holiday promo')
```

> Status: alpha. The API may still change before 1.0.

## Features

- **Typed declarations** in each app's `dials.py`: 18 built-in types, validators, choices, nullable, per-dial
  `env_defaults`, cross-dial `clean()`, abstract groups, custom types.
- **A real admin**: a dashboard, one page per group with sections, global search, status badges, reset to default,
  history with one-click restore, stale-form protection, per-group permissions.
- **Reads from memory**: one query per change for the whole fleet, propagated through a version stamp in your cache.
  Keeps the last known values when the database or cache is down.
- **Audit trail** for every write path (admin, code, CLI, import): old value, new value, user, reason, source, and a
  `dial_changed` signal after commit.
- **Environments**: defaults per environment, optional stored values per environment, locks from environment
  variables, JSON export and import to promote configuration.
- **Encryption at rest** for secrets, with key rotation and masking everywhere.
- **Tooling**: a `manage.py dials` CLI, `override_dials` for tests, template tag and context processor, system
  checks, and a three-step migration from django-constance.

## Quick start

Requires Python 3.10+ and Django 4.2+. The steps below assume your project has an app called `billing`.

**1. Install.** The `encryption` extra is only needed to store secrets.

```bash
pip install "django-dials[encryption]"
```

**2. Configure.** Add the app and, in production, a cache that all your workers share. The cache is how one worker
tells the others that a value changed.

```python
# settings.py
INSTALLED_APPS = [
    # ... your apps ...
    'django_dials',
]

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',  # needs: pip install redis
        'LOCATION': 'redis://localhost:6379/0',
    }
}

ENVIRONMENT = 'prod'  # optional: selects the env_defaults
DIALS_ENCRYPTION_KEYS = [os.environ['DIALS_KEY']]  # only if you store secrets
```

Generate a value for `DIALS_KEY` with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**3. Create the tables.**

```bash
python manage.py migrate
```

**4. Declare your dials** in a `dials.py` inside any installed app. It is found automatically, like `admin.py`.

```python
# billing/dials.py
import django_dials as d


class BillingDials(d.DialGroup):
    """Trials and payment provider credentials."""

    trial_days = d.IntegerDial(14, min_value=1, max_value=90, env_defaults={'prod': 30})
    currency = d.ChoiceDial('usd', choices=['usd', 'eur'])
    signups_open = d.BooleanDial(True, help_text='Turn off to pause new signups.')
    stripe_secret_key = d.SecretDial()
```

The class is a **group** and each attribute is a **dial**. A dial's key is the group name plus the attribute name:
`billing.trial_days`.

**5. Read them** anywhere in your code, as plain Python values:

```python
from billing.dials import BillingDials


def trial_has_ended(days_since_signup):
    return days_since_signup > BillingDials.trial_days
```

Read a dial where you use it, inside the function or view. A value copied into a module-level constant or a default
argument is fixed at import and will not follow later changes.

**6. Change them** without a deploy: open **Dials** in the Django admin, or use code or the command line (below).

## Common tasks

### Change a value from code

```python
from django_dials import dials

dials.set('billing.trial_days', 21, user=request.user, reason='Holiday promo')
dials.set_many({'billing.trial_days': 7, 'billing.currency': 'eur'}, user='deploy-bot')
dials.reset('billing.trial_days', user=request.user)  # back to the default
```

An invalid value raises Django's `ValidationError` and nothing is saved.
More: [Reading and writing](https://github.com/AbdulWajid768/django-dials/blob/main/docs/reading-and-writing.md).

### Change a value from the command line

```bash
python manage.py dials list
python manage.py dials set billing.trial_days 21 --reason "Holiday promo" --by ops
python manage.py dials history billing.trial_days
python manage.py dials reset billing.trial_days
```

More: [Command line](https://github.com/AbdulWajid768/django-dials/blob/main/docs/cli.md).

### Use a dial in a template

```django
{% load dials %}
{% dial "billing.signups_open" as signups_open %}
{% if signups_open %}<a href="/signup/">Start your trial</a>{% endif %}
```

### Fix a value for one deployment

An environment variable named `DIALS_<GROUP>__<NAME>` locks a dial. The admin shows it as locked and writes are refused.

```bash
export DIALS_BILLING__TRIAL_DAYS=30
```

More: [Environments](https://github.com/AbdulWajid768/django-dials/blob/main/docs/environments.md).

### Override a value in tests

```python
from billing.dials import BillingDials
from django_dials import override_dials


@override_dials(billing__trial_days=3)  # double underscore for the dot
def test_short_trial():
    assert BillingDials.trial_days == 3
```

More: [Testing](https://github.com/AbdulWajid768/django-dials/blob/main/docs/testing.md).

### React to a change

```python
from django.dispatch import receiver

from django_dials import dial_changed


@receiver(dial_changed)
def on_change(sender, key, old_value, new_value, user, reason, **kwargs):
    print(f'{key} changed by {user}: {reason}')
```

The signal is sent after the change is committed. `old_value` and `new_value` are the real values, secrets included, so do
not log them for a `SecretDial`. Import the module that holds your receivers in your app's `AppConfig.ready()`.

## Documentation

| | |
|---|---|
| [Getting started](https://github.com/AbdulWajid768/django-dials/blob/main/docs/getting-started.md) | install, configure, first group |
| [Defining dials](https://github.com/AbdulWajid768/django-dials/blob/main/docs/defining-dials.md) | types, options, groups, validation, custom types |
| [Reading and writing](https://github.com/AbdulWajid768/django-dials/blob/main/docs/reading-and-writing.md) | Python API, signals, templates, async, errors |
| [The admin](https://github.com/AbdulWajid768/django-dials/blob/main/docs/admin.md) | what staff see, permissions |
| [Environments](https://github.com/AbdulWajid768/django-dials/blob/main/docs/environments.md) | local / stage / prod, locks, promotion |
| [Encryption](https://github.com/AbdulWajid768/django-dials/blob/main/docs/encryption.md) | keys, rotation, threat model |
| [Caching and consistency](https://github.com/AbdulWajid768/django-dials/blob/main/docs/caching.md) | what a read costs, failure modes, tuning |
| [Command line](https://github.com/AbdulWajid768/django-dials/blob/main/docs/cli.md) | every `manage.py dials` command |
| [Testing](https://github.com/AbdulWajid768/django-dials/blob/main/docs/testing.md) | `override_dials` |
| [Migrating from django-constance](https://github.com/AbdulWajid768/django-dials/blob/main/docs/migrating-from-constance.md) | generator, importer, drop-in `config` |
| [Settings reference](https://github.com/AbdulWajid768/django-dials/blob/main/docs/settings.md) | `DIALS_*` settings, system checks, models |

[FEATURES.md](https://github.com/AbdulWajid768/django-dials/blob/main/FEATURES.md) holds the research behind the design, a comparison with the other packages, and the
roadmap. [CHANGELOG.md](https://github.com/AbdulWajid768/django-dials/blob/main/CHANGELOG.md) lists changes.

## Compared with django-constance

| | django-constance | django-dials |
|---|---|---|
| Declaration | One dict in settings.py | Typed classes in each app's `dials.py` |
| Admin | One page for every key, no search | Dashboard, a page per group, search, history, restore |
| Types | 11 built-ins; custom types are form-field paths | 18 typed classes; subclass `Dial` for your own |
| Read cost | A database or cache round trip per `config.X` | A memory lookup |
| Defaults | Written to the database on first read | Stay in code; only overrides are stored |
| Who and when | Field names only, admin saves only | User, time, old and new value, reason and source, for every write path |
| Environments | No | Defaults and values per environment, locks from env vars |
| Secrets | No encryption | Fernet at rest, key rotation, masked everywhere |
| Validation | Per field | Per dial, plus cross-dial `clean()` |

Moving over takes three commands: [Migrating from django-constance](https://github.com/AbdulWajid768/django-dials/blob/main/docs/migrating-from-constance.md).

## Development

```bash
uv venv && uv pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
cd example && python manage.py migrate && python manage.py runserver   # demo admin
```

The tests use SQLite and an in-memory cache. To run them on Postgres and Redis, as CI also does (the Redis database is
flushed):

```bash
uv pip install -e ".[dev,services]"
PGHOST=localhost PGUSER=postgres PGPASSWORD=postgres TEST_POSTGRES_DB=postgres TEST_REDIS_URL=redis://localhost:6379/15 pytest
```

## License

MIT
