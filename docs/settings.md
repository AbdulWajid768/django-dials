# Settings reference

All settings are optional.

| Setting | Default | Meaning |
|---|---|---|
| `DIALS_ENVIRONMENT` | derived | Explicit environment name. Otherwise `settings.ENVIRONMENT`, `$DIALS_ENVIRONMENT`, `$ENVIRONMENT`, in that order; lower-cased. |
| `DIALS_SCOPE_VALUES_BY_ENVIRONMENT` | `False` | Writes without an explicit environment create rows for the current environment instead of global rows. |
| `DIALS_CACHE_ALIAS` | `'default'` | The cache that carries the version stamp and the shared snapshot. |
| `DIALS_CACHE_PREFIX` | `'dials'` | Key prefix in that cache. |
| `DIALS_LOCAL_CACHE_TTL` | `1.0` | Seconds between version-stamp checks in a process. |
| `DIALS_ENCRYPTION_KEYS` | `[]` | Fernet keys, newest first. Empty: derived from `SECRET_KEY` (warning `dials.W001`). |
| `DIALS_ENV_VAR_OVERRIDES` | `True` | Honour `DIALS_<NAMESPACE>__<NAME>` environment variables as locks. |
| `DIALS_ENV_VAR_PREFIX` | `'DIALS_'` | Prefix of those variables. |
| `DIALS_OVERRIDES` | `{}` | Locks from settings: `{'billing.trial_days': 30}`. An environment variable for the same dial wins. |
| `DIALS_AUTODISCOVER_MODULE` | `'dials'` | Module name looked for in each installed app. |
| `DIALS_MAX_VALUE_BYTES` | `65536` | Largest serialized value accepted. |

## System checks

Run with `manage.py check`.

| Id | Level | Meaning |
|---|---|---|
| `dials.E001` | error | A dial's default (or an `env_defaults` entry) fails its own validation. |
| `dials.E002` | error | `DIALS_OVERRIDES` names a dial that does not exist. |
| `dials.E003` | error | An encrypted dial is declared but `cryptography` is not installed. |
| `dials.E004` | error | A locked value (environment variable or `DIALS_OVERRIDES`) is invalid for its dial. |
| `dials.W001` | warning | No `DIALS_ENCRYPTION_KEYS`; secrets are encrypted with a key derived from `SECRET_KEY`. |
| `dials.W002` | warning | The dials cache is per-process (LocMem or Dummy) and `DEBUG` is off; other workers will not see changes. |
| `dials.W003` | warning | Stored rows exist for dials that no longer exist; run `manage.py dials prune`. |

## Models

`django_dials.DialValue`: one row per stored override (`key`, `environment`, `value`, `revision`, `updated_at`,
`updated_by`, `updated_by_repr`). `django_dials.DialChange`: the append-only audit log (`key`, `environment`,
`action`, `old_value`, `new_value`, `changed_by`, `changed_by_repr`, `source`, `reason`, `changed_at`). Both are
plain models you can query; write through the API so the cache and audit stay consistent.
