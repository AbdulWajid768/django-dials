# Migrating from django-constance

Three commands and one import change. Nothing is lost: the stored values move over with an audit entry each, and the
old `config` object keeps working while you update call sites.

## 1. Generate `dials.py` from `CONSTANCE_CONFIG`

With constance still configured:

```bash
python manage.py dials from-constance --output core/dials.py
```

The generator turns each `CONSTANCE_CONFIG` entry into a typed dial and each `CONSTANCE_CONFIG_FIELDSETS` entry into a
group. Keys are lower-cased (`TRIAL_DAYS` becomes `trial_days`).

| constance | django-dials |
|---|---|
| `(14, 'help')` | `IntegerDial(14, help_text='help')` |
| `('x', 'help')` | `StringDial`; `TextDial` for multi-line or long defaults |
| a key containing `secret`, `password`, `token`, `api_key` | `SecretDial()` with a comment: it is now encrypted |
| `bool`, `float`, `Decimal`, `date`, `datetime`, `time`, `timedelta`, `list`, `dict` | the matching dial |
| `CONSTANCE_ADDITIONAL_FIELDS` entry with `choices` | `ChoiceDial(choices=...)` |
| with a `Textarea` widget | `TextDial` |
| with an `EmailField` / `URLField` / `JSONField` path | `EmailDial` / `URLDial` / `JSONDial` |
| anything else | `StringDial` with a `# TODO` comment |

Open the file and resolve the `TODO` comments. Add `min_value`, `env_defaults`, sections and a `clean` while you are
there; that is the point of the move.

If you have no fieldsets, everything lands in one `ConstanceDials` group. Split it into groups now, before the import,
because the group's namespace is part of each key.

## 2. Import the stored values

```bash
python manage.py migrate
python manage.py dials import-constance --dry-run
python manage.py dials import-constance
```

While constance is still in `INSTALLED_APPS`, the command reads through constance's own `config` object, so every
backend (database, Redis, memory) and every codec version is handled. Once constance is removed from settings, it
reads the `constance_constance` table directly (`--source table`, `--prefix` for `CONSTANCE_DATABASE_PREFIX`). The
first line of output says which source was used.

Keys are matched to dials by name (`TRIAL_DAYS` to the dial `trial_days` in any group). When you renamed one, or the
same name exists in two groups, the key is skipped with a warning until you say which: `--map
TRIAL_DAYS=billing.trial_days`. Values that equal the dial's default
are skipped, so defaults stay in code.

Every imported value gets an audit entry with source `import`.

## 3. Switch the call sites

The fastest path is one import change:

```python
# before
from constance import config

# after
from django_dials.compat.constance import config

config.TRIAL_DAYS  # reads the dial named trial_days
config.TRIAL_DAYS = 21  # dials.set(...), recorded with source 'compat'
```

The shim resolves a constance key to the one dial with that name, in any group. An ambiguous name (two groups with a
`trial_days`) raises `UnknownDialError` with both keys, so read it by the full key instead.

The same module covers the other constance entry points:

| constance | django-dials |
|---|---|
| `from constance import config` | `from django_dials.compat.constance import config` |
| `from constance.test import override_config` | `from django_dials.compat.constance import override_config` |
| `'constance.context_processors.config'` in `TEMPLATES` | `'django_dials.compat.constance.context_processor'` (keeps `{{ config.TRIAL_DAYS }}` working) |
| `constance.signals.config_updated` (`key`, `old_value`, `new_value`, `user`) | `django_dials.dial_changed` (`key` is the full dial key, plus `environment`, `source`, `reason`) |

Then, at your own pace, replace `config.TRIAL_DAYS` with `BillingDials.trial_days`, which is typed, or
`dials.billing.trial_days`, and `{{ config.X }}` with `{% dial "site.x" %}`.

## 4. Remove constance

Delete `CONSTANCE_*` from settings and `constance` (and `constance.backends.database`) from `INSTALLED_APPS`. The
`constance_constance` table can be dropped once you are satisfied; `import-constance` can be re-run from it until
then with `--source table`.

## What changes for your team

- **Admin:** one page per group under *Dials*, with search and history, instead of one page for everything.
- **Defaults:** stay in code. constance wrote the default to the database on first read, so changing a code default
  had no effect on an existing deployment; here a code default applies until someone overrides it.
- **Reads:** `config.X` cost a database or cache round trip each time. A dial read is a memory lookup.
- **Types:** values come back as the declared type. A constance `str` holding JSON should become a `JSONDial` or
  `ListDial`, so it is parsed once, at write time.
- **Secrets:** a `SecretDial` is encrypted at rest and never shown. Set `DIALS_ENCRYPTION_KEYS` before importing
  real secrets; see [Encryption](encryption.md).
