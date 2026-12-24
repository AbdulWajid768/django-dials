# Environments

Most projects run the same code as `local`, `dev`, `stage` and `prod`. django-dials uses the environment name in
three places.

## Naming the environment

The name is the first of these that is set, lower-cased:

1. `settings.DIALS_ENVIRONMENT` (an explicit `''` means "no environment")
2. `settings.ENVIRONMENT`
3. the `DIALS_ENVIRONMENT` environment variable
4. the `ENVIRONMENT` environment variable

So a project that already has `ENVIRONMENT = 'prod'` needs nothing more. Set `DIALS_ENVIRONMENT` only to override.

## Defaults per environment

```python
trial_days = d.IntegerDial(14, env_defaults={'prod': 30, 'stage': 7})
```

With no stored value, prod reads 30, stage 7 and everything else 14. The admin shows a **`prod` default** badge so
nobody wonders where 30 came from.

## Stored values per environment

Two deployment shapes:

**One database per environment** (the common case). Nothing to configure: each environment's database holds its own
overrides.

**One database shared by several environments.** Set:

```python
DIALS_SCOPE_VALUES_BY_ENVIRONMENT = True
```

Admin, CLI and `dials.set` writes then create rows for the current environment only, and a global row (one with no
environment) is the fallback for environments without their own. A write with an explicit `environment=` argument
(or `--environment` on the CLI) always targets that environment.

A write without an environment, where scoping is off, updates whichever row is in effect, so an environment-scoped
row never silently shadows a global change. A reset removes both the current environment's row and the global one, so
the code default applies again; other environments' rows are kept. With scoping on, or with an explicit environment,
a reset removes only that environment's row, and a global value, if there is one, shows through.

## Locking a value from the outside

An environment variable pins a dial for that deployment:

```bash
DIALS_BILLING__TRIAL_DAYS=30    # DIALS_<NAMESPACE>__<NAME>, upper-cased
```

So does `DIALS_OVERRIDES = {'billing.trial_days': 30}` in settings; the environment variable wins if both are set. The admin shows a **Locked** badge, the API raises
`DialLockedError` on writes, and the system check `dials.E004` fails at startup if the locked value is invalid.
Environment-variable locks are parsed like CLI input (`true`, `1:30:00`, JSON for lists and dicts).

## Promoting configuration

```bash
# on stage
manage.py dials export > dials.json
# on prod
manage.py dials import dials.json --dry-run
manage.py dials import dials.json --reason "Promote from stage"
```

Secrets are left out of an export unless `--include-secrets` is given.

## Resolution order

For a read of `billing.trial_days` in environment `prod`, the first that applies wins:

1. a test override (`override_dials`)
2. a lock: `DIALS_BILLING__TRIAL_DAYS`, then `DIALS_OVERRIDES`
3. the stored row for `prod`
4. the stored global row
5. `env_defaults['prod']`
6. `default`
