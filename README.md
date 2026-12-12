# django-dials

Typed, cached and audited runtime settings for Django.

django-dials is for values you want to change without a deploy: trial length, feature switches, banner text, API
endpoints, provider keys. You declare them in code as typed classes and edit them in a grouped admin. Reads come from
an in-process snapshot, so they cost no queries and no cache calls, and every change is recorded with who made it,
when and why.

> Status: pre-alpha (0.1.0.dev0). The API may change. See [FEATURES.md](FEATURES.md) for the research behind it
> and the roadmap.

## Why another one?

django-constance is the usual choice. Its gaps are the reason this package exists:

| | django-constance | django-dials |
|---|---|---|
| Declaration | One dict in settings.py | Typed `DialGroup` classes in each app's `dials.py` |
| Admin | One page; fieldsets must list every key; no search | Dashboard, a page per group, global search, sections |
| Types | 11 built-ins; custom types are form-field paths | 18 typed dial classes; subclass `Dial` for your own |
| Read cost | A backend round trip on every `config.X` | One query per change, then served from memory |
| Cross-worker updates | Immediate, or stale for up to a TTL with CachingRedis | A version stamp bumped on commit; every worker reloads within `LOCAL_CACHE_TTL` (1 s) |
| Defaults | Written to the database on first read | Stay in code; only overrides are stored |
| Who and when | `LogEntry` with field names, admin saves only | User, time, revision, old→new, reason and source, for every write path; one-click restore |
| Environments | No | `env_defaults={'prod': …}`, optional values per environment, locks from env vars |
| Secrets | No encryption | Fernet encryption at rest, key rotation, masked everywhere |
| Validation | Per field | Per dial, plus a cross-field `clean()` on the group |

## Quick start

```bash
pip install "django-dials[encryption]"
```

```python
# settings.py
INSTALLED_APPS = [..., 'django_dials']
DIALS_ENVIRONMENT = 'prod'  # local / dev / stage / prod …
DIALS_ENCRYPTION_KEYS = [os.environ['DIALS_KEY']]  # Fernet keys, newest first
CACHES = {'default': {...}}  # a shared cache (Redis, Memcached, database)
```

```bash
python manage.py migrate
```

```python
# billing/dials.py  (autodiscovered)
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

```python
from billing.dials import BillingDials
from django_dials import dials

BillingDials.trial_days  # 30 in prod, typed as int
dials.billing.currency  # 'usd'
dials['billing.monthly_price']  # Decimal('9.99')

dials.set('billing.trial_days', 21, user=request.user, reason='Holiday promo')  # True when it changed
dials.reset('billing.trial_days')
dials.describe('billing.trial_days')  # DialState: value, source, default, updated_by, updated_at, revision
```

The admin lives under **Dials** in the Django admin.

## Value resolution

From highest priority to lowest:

1. `override_dials(...)` in tests.
2. **Locked** values: the environment variable `DIALS_<NAMESPACE>__<NAME>` (for example
   `DIALS_BILLING__TRIAL_DAYS=30`), then `DIALS_OVERRIDES`. The admin shows them as locked and refuses writes.
3. A stored value for the current environment. Such rows are written when `DIALS_SCOPE_VALUES_BY_ENVIRONMENT = True`
   or with `--environment`. A write without an environment updates whichever row is in effect, so an
   environment row never hides a global change.
4. A stored global value.
5. `env_defaults[DIALS_ENVIRONMENT]`.
6. `default`.

## Caching model

- Each process holds one snapshot of every stored value, loaded with **one query**.
- Reads are served from memory.
- Every `DIALS_LOCAL_CACHE_TTL` seconds (1 s by default) the process reads one key, the shared version stamp, from
  the Django cache.
- A write bumps the stamp in `transaction.on_commit`. The first process to notice reloads and puts the snapshot in
  the cache for the others.
- If the database or cache is unavailable, the last known good values are kept.
- A stored value the current code cannot read (a changed type, or a secret encrypted with a key that is no longer
  configured) is logged, shown as *Unreadable* in the admin, and the default is used.
- Inside a transaction that has written a dial, that thread reads its own change back from the database until the
  transaction ends.
- No queries run at import time, so the app also starts before `migrate` has run.

## Environments

```python
trial_days = d.IntegerDial(14, env_defaults={'prod': 30, 'stage': 7})
```

The environment name is read from the first of: `settings.DIALS_ENVIRONMENT`, `settings.ENVIRONMENT`, the
`DIALS_ENVIRONMENT` environment variable, the `ENVIRONMENT` environment variable. Names are lower-cased, so a
project that already has `ENVIRONMENT = 'prod'` needs no extra setting; `DIALS_ENVIRONMENT` is the explicit override.

- **Separate database per environment (the common case):** each deployment names its environment and its database
  holds that environment's overrides.
- **Shared database:** also set `DIALS_SCOPE_VALUES_BY_ENVIRONMENT = True`. Admin and CLI writes then apply only to
  the current environment, and a global row is the fallback.
- **Promote from one environment to another:**

  ```bash
  manage.py dials export > stage.json
  manage.py dials import stage.json
  ```

## Audit trail

- Each stored value carries `updated_by`, `updated_at` and `revision`.
- Every change, from the admin, code, CLI or an import, appends a `DialChange` row: old value, new value, user,
  reason, source and environment.
- The **Change history** page filters by key, group or user, and can restore any past value.
- `dial_changed` is sent after commit:

  ```python
  from django_dials.signals import dial_changed


  @receiver(dial_changed)
  def notify(sender, key, old_value, new_value, user, **kwargs): ...
  ```

## Encryption

- `SecretDial()` and any dial declared with `encrypted=True` are stored as Fernet tokens, in the audit log too.
- Values returned by reads are copies; mutating them does not change the cached value or the default.
- Set `DIALS_ENCRYPTION_KEYS` to a list of keys. Generate one with
  `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
- To rotate, put a new key first in the list, run `manage.py dials rotate-keys`, then drop the old key.
- Without keys, a key is derived from `SECRET_KEY` (and from each entry of `SECRET_KEY_FALLBACKS`, so a routine
  rotation keeps old values readable), and a system check warns about it.

## Testing

```python
from django_dials import override_dials


@override_dials(billing__trial_days=3)
def test_short_trial(): ...


with override_dials({'billing.currency': 'eur'}):
    ...
```

## CLI

```
manage.py dials list [prefix] [--modified] [--json]
manage.py dials get billing.trial_days
manage.py dials set billing.trial_days 21 --reason "promo" --by deploy-bot [--environment stage]
manage.py dials reset billing.trial_days
manage.py dials history [key|namespace.] [--limit 50]
manage.py dials export [--include-secrets] > dials.json
manage.py dials import dials.json [--dry-run]
manage.py dials prune [--yes]               # stored values whose dial was removed
manage.py dials rotate-keys
manage.py dials import-constance [--map OLD_KEY=group.name] [--dry-run]
```

## Templates

```django
{% load dials %}{% dial "general.banner" as banner %}{{ banner }}
```

You can also add `django_dials.context_processors.dials_context` and use `{{ dials.general.banner }}`.

## Settings

| Setting | Default | |
|---|---|---|
| `DIALS_ENVIRONMENT` | *(see Environments)* | Explicit environment name; otherwise `ENVIRONMENT` is used |
| `DIALS_SCOPE_VALUES_BY_ENVIRONMENT` | `False` | Store writes per environment |
| `DIALS_CACHE_ALIAS` | `'default'` | Shared cache for the version stamp and snapshot |
| `DIALS_LOCAL_CACHE_TTL` | `1.0` | Seconds between version checks |
| `DIALS_ENCRYPTION_KEYS` | `[]` | Fernet keys, newest first |
| `DIALS_ENV_VAR_OVERRIDES` / `DIALS_ENV_VAR_PREFIX` | `True` / `'DIALS_'` | Lock values from environment variables |
| `DIALS_OVERRIDES` | `{}` | Lock values from settings |
| `DIALS_MAX_VALUE_BYTES` | `65536` | Largest serialized value accepted; the whole snapshot is cached, so keep values small |

## Development

```bash
uv venv && uv pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
cd example && python manage.py migrate && python manage.py runserver   # demo admin
```

## License

MIT
