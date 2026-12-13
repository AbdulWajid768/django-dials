# Reading and writing

## Reading

Three equivalent ways:

```python
from billing.dials import BillingDials
from django_dials import dials

BillingDials.trial_days  # typed: your editor knows it is an int
dials.billing.trial_days  # dynamic
dials['billing.trial_days']  # by key
dials.get('billing.trial_days')
dials.all()  # {'billing.trial_days': 30, ...}
```

A read never queries the database once the process has loaded its snapshot. The value you get is a copy: mutating a
returned list or dict changes nothing.

An unknown name raises `AttributeError` from the accessor (so `getattr(dials.billing, 'x', default)` works) and
`UnknownDialError` from `dials['x']`.

### What a value is, and where it came from

```python
state = dials.describe('billing.trial_days')
state.value  # 21
state.source  # 'database' | 'default' | 'env-default' | 'locked-env' | 'locked-settings' | 'test-override' | 'unreadable'
state.default  # 30 (the default for this environment)
state.updated_by  # 'alice'
state.updated_at  # datetime
state.revision  # 3
state.is_modified, state.is_locked
```

`describe` reads the database, not the snapshot, so it is for admin screens and diagnostics, not hot paths.

## Writing

```python
dials.set('billing.trial_days', 21, user=request.user, reason='Holiday promo')  # True if it changed
dials.set_many({'billing.trial_days': 21, 'billing.currency': 'eur'}, user=request.user)  # ['billing.trial_days', ...]
dials.reset('billing.trial_days', user=request.user)  # back to the default
```

Every write:

1. coerces and validates the value (`ValidationError` on failure),
2. runs the group's `clean` with the other dials' current values,
3. refuses a locked dial (`DialLockedError`),
4. stores the row and an audit entry in one transaction, skipping dials whose value did not change,
5. after commit, bumps the shared version so every worker reloads, and sends `dial_changed`.

`user` may be a user object or a string such as `'deploy-bot'`; `source` defaults to `'code'` and is recorded in
the history. Pass `environment='stage'` to write a row for one environment (see [Environments](environments.md)).

Inside `transaction.atomic()`, a thread that has written a dial reads its own change back until the transaction
ends; other threads and processes see it after the commit.

### Signals

```python
from django.dispatch import receiver

from django_dials import dial_changed


@receiver(dial_changed)
def on_change(sender, key, old_value, new_value, environment, user, source, reason, **kwargs): ...
```

Sent after commit with Python values, once per changed dial. `sender` is the group class. A receiver that raises is
logged and does not affect the others.

## Templates

```django
{% load dials %}
{% dial "site.banner" as banner %}
{% if banner %}<div class="banner">{{ banner }}</div>{% endif %}
```

Or add `django_dials.context_processors.dials_context` to `TEMPLATES[...]['OPTIONS']['context_processors']` and
write `{{ dials.site.banner }}`.

## Async code

Reads from an async view or task are safe. The first read in a process runs its one query on a worker thread; later
reads come from memory. Writes are synchronous: wrap them in `sync_to_async`.

## Errors

| Exception | When |
|---|---|
| `UnknownDialError` | the key is not registered |
| `DialLockedError` | writing a dial pinned by an environment variable or `DIALS_OVERRIDES` |
| `DialsDecryptionError` | a stored secret cannot be decrypted with the configured keys (reads fall back to the default; `describe` reports `unreadable`) |
| `DialsConfigurationError` | a group or dial is declared wrongly; raised at import |
| `django.core.exceptions.ValidationError` | a value fails validation or the group's `clean` |

All extend `DialsError` except `ValidationError`.
