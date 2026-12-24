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

## Install

```bash
pip install "django-dials[encryption]"
```

Add `'django_dials'` to `INSTALLED_APPS`, run `migrate`, create a `dials.py` in an app. The full walkthrough is in
[Getting started](https://github.com/AbdulWajid768/django-dials/blob/main/docs/getting-started.md).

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
