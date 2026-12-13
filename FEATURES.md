# django-dials — research and feature list

This document records what existing runtime-settings tools offer, where they fall short, and which features
django-dials ships now (✅) versus plans (🗓). The research was done in December 2026 from each project's own
README, docs and source.

## 1. The landscape

### Django packages

| Package (latest) | Declared as | Types | Read cost / caching | Admin | History | Scopes |
|---|---|---|---|---|---|---|
| **django-constance** 4.5.0 | One `CONSTANCE_CONFIG` dict in settings.py | 11 built-ins; extra types through `CONSTANCE_ADDITIONAL_FIELDS` (form-field paths) | Backend round trip on **every** `config.X` (1 SELECT, or 1 cache GET with `DATABASE_CACHE_BACKEND`); `CachingRedisBackend` serves from memory but other workers stay stale for up to 60 s | One page. `CONSTANCE_CONFIG_FIELDSETS` groups fields on that page and must list every key. Has a "modified" column and reset-to-default; no search | Since 4.4: a `LogEntry` with changed field *names* only, admin saves only | Global |
| **django-dynamic-preferences** 1.17.0 | Classes in an autodiscovered registry, grouped by section | 15 incl. model choice and file | Per-key cache; missing rows are **inserted on first read** | Plain ModelAdmin, one row per preference; search and filter, no reset | None | Global, per-user, per-instance |
| **django-extra-settings** 0.15.0 | DB rows created in the admin (no code schema) | 15, not extensible | Per-key cache; bulk fill on miss | Changelist with inline edit and search | None | Global |
| **django-sysconfig** 1.2.0 | `@register_config` classes with sections | 7 incl. Fernet-encrypted Secret | Shared-cache GET on every call | One page per app | None | Global |
| **django-content-settings** 0.29.2 | Constants in an autodiscovered module | Many, extensible | Bulk load into memory plus a shared checksum per request or task (best design found) | Search, tags, reset, history, preview, per-setting permissions | Yes | Global (user-defined) |
| **django-solo** 2.8.0 | One singleton model per group | Any model field | 1 query per call, or opt-in whole-object cache | Singleton form | Model LogEntry | Global |
| **django-dbsettings** 1.4.0 | `Group` classes on apps or models | 13 | Per-key cache | Per-app editor | None | Global, per-site |
| **django-config-models** 3.1.0 | Append-only models (each change is a row) | Any model field | Cached `current()` | Model admin | Full (append-only rows) | Keyed |
| **django-waffle** / **django-flags** | Flags, switches, samples | Boolean only | Per-object cache / none | Yes | No | Users, groups, percent |

### Hosted products

The hosted products reviewed were LaunchDarkly, ConfigCat, Flagsmith, Unleash, AWS AppConfig, Firebase Remote Config,
GrowthBook, Consul KV and Spring Cloud Config. Their common features:

- **Typing and validation:** typed values with schema validation before publishing (AppConfig validators, GrowthBook,
  ConfigCat).
- **Per-environment values:** an environment dimension on every value.
- **Change trail:** audit logs with who, when, old and new value, and a comment; versioned history with one-click
  rollback.
- **Change control:** drafts, approvals and scheduled changes (LaunchDarkly, Unleash, GrowthBook, Flagsmith, ConfigCat).
- **SDK caching:** an in-memory copy kept current by polling or streaming, which **keeps the last known values when the
  service is down**, with in-code fallbacks.
- **Promotion:** import/export of the whole configuration between stages.
- **Hygiene:** stale-key detection, an "unknown key" check, and tags and search across many keys.
- **Integrations:** signed webhooks on change, and per-environment or per-project RBAC.

### Gaps that no Django package covers fully

1. **Cross-worker invalidation with no cost per read.** Only content-settings has it.
2. **History that records old and new values, for every write path** (admin, code, CLI).
3. **A grouped, searchable admin that has reset, a "modified" flag, and who/when information together.**
4. **Defaults that stay in code.** constance and dynamic-preferences write the default to the database on first read,
   so a later change to the code default never takes effect.
5. **Cross-field validation.**
6. **Secrets encrypted at rest.** Only sysconfig has it.
7. **Per-environment defaults and values.**

## 2. Feature list

### Declaration and types
- ✅ Class-based groups (`class Billing(DialGroup)`) in an autodiscovered `dials.py`, one admin page per group.
- ✅ Namespaced keys (`billing.trial_days`) with a typed read: `Billing.trial_days` is an `int` to the type checker
  (`Dial[T]` descriptors).
- ✅ Dynamic access: `dials.billing.trial_days`, `dials['billing.trial_days']`.
- ✅ 18 built-in types: boolean, integer, float, decimal, string, text, email, URL, color, secret, choice,
  multiple choice, date, datetime, time, duration, JSON (with optional JSON Schema), and typed list.
- ✅ Custom types: subclass `Dial` and override `to_python`, `serialize`, `deserialize` and `formfield`.
- ✅ Per-dial validators, min/max, length, regex and choices.
- ✅ Cross-field validation through a `clean(values)` classmethod on the group.
- ✅ Sections within a group, labels, help text, tags and deprecation flags.
- ✅ Abstract groups and inheritance.
- 🗓 Model reference type (foreign-key-like, cached by primary key), file and image types.
- 🗓 Callable or computed choices refreshed at runtime.

### Performance and caching
- ✅ Defaults live in code and are **never written on read**; only overrides are stored.
- ✅ One query loads every override into an in-process snapshot. After that, reads run with **no queries and no cache
  calls**.
- ✅ A shared version stamp in the Django cache is checked at most every `DIALS_LOCAL_CACHE_TTL` seconds (1 s by
  default). A change bumps the stamp in `transaction.on_commit`, so every worker reloads.
- ✅ The snapshot itself is shared through the cache, so the first worker to reload pays the one query.
- ✅ When the database or cache is down, the last known good values are kept; defaults are used only on a cold start.
- ✅ No database access at import time. Works before migrations have run.
- ✅ Safe inside asyncio: the one query runs on a worker thread when an event loop is running.
- ✅ Thread-safe snapshot swaps.
- ✅ System check warns when the cache is per-process (LocMem or Dummy) outside DEBUG.
- 🗓 Optional Redis pub/sub push invalidation; reload hooks at request start and Celery task start.

### Audit and change control
- ✅ Every stored value records `updated_by`, `updated_at` and a revision number. The admin shows "Changed 3 h ago by
  alice".
- ✅ An append-only `DialChange` audit log with old value, new value, user (with a text copy that survives user
  deletion), source (admin, cli, code, import), reason and environment.
- ✅ One-click **restore** of any past value, which is recorded as a rollback.
- ✅ Optional **required reason** per group (`Meta.require_reason`).
- ✅ `dial_changed` signal sent after commit with old and new values.
- 🗓 Drafts and approvals (four-eyes) for selected groups; scheduled changes (apply at a set time); diff view;
  signed webhooks; per-key protection against deletion.

### Environments
- ✅ Environment name picked up from `settings.ENVIRONMENT` or `$ENVIRONMENT` (with `DIALS_ENVIRONMENT` as the
  explicit override) and `env_defaults={'prod': 30}` per dial.
- ✅ Optional values per environment (`DIALS_SCOPE_VALUES_BY_ENVIRONMENT`) for deployments that share a database. A
  value scoped to an environment takes precedence over a global one.
- ✅ **Locked overrides**: an environment variable (`DIALS_BILLING__TRIAL_DAYS=30`) or `DIALS_OVERRIDES` pins a value.
  The admin shows it as locked and the API refuses writes to it.
- ✅ JSON export and import, to promote configuration from stage to prod. Secrets are excluded unless asked for.
- 🗓 Side-by-side comparison of values across environments in the admin.

### Security
- ✅ `encrypted=True` on any dial, and `SecretDial` (encrypted by default): Fernet at rest, including in the audit log.
- ✅ Key rotation through `DIALS_ENCRYPTION_KEYS` (newest first) and `manage.py dials rotate-keys`.
- ✅ Secrets are masked everywhere (admin, history, CLI, export). A blank admin submission keeps the stored secret.
- ✅ Permissions: Django model permissions by default, and `view_permission` / `change_permission` per group.
  View-only users see a read-only page.
- ✅ System checks: missing `cryptography`, keys derived from SECRET_KEY, invalid defaults, unknown override keys,
  orphaned rows.
- 🗓 Pluggable key providers (AWS KMS, Vault), and secrets read from external stores.

### Admin UX
- ✅ A dashboard with group cards, counts of changed dials, and recent changes.
- ✅ A sidebar listing groups, with a **global search** over key, label, help text and tags.
- ✅ Per-group pages with sections. Each dial shows its key, type, help text, a status badge (Default, `prod` default,
  Modified, Locked, Encrypted), the default value, who changed it and when, a reset checkbox and a history link.
- ✅ Only the dials that changed are saved; the save is atomic and makes one cache bump.
- ✅ Change history filtered by key, group or user, with restore.
- ✅ Native admin look in light and dark mode; responsive.
- 🗓 Bulk edit across groups, a JSON editor widget, previews and "preview only for me".

### Developer tooling
- ✅ `override_dials(...)` as a decorator (function or TestCase class) or a context manager. It validates the values
  you pass.
- ✅ `manage.py dials list | get | set | reset | history | export | import | prune | rotate-keys | import-constance`.
- ✅ **Migration from constance**: `dials from-constance` generates a typed `dials.py` from `CONSTANCE_CONFIG`,
  `dials import-constance` copies the stored values through constance itself (any backend) or straight from its
  database table, and `django_dials.compat.constance` provides a drop-in `config` object and `override_config`.
- ✅ Template tag `{% dial "site.banner" %}` and a `dials` context processor.
- 🗓 A DRF/JSON API (read for the frontend, write for staff), a pytest plugin with fixtures, type stubs, and a
  stale-dial report.

### Robustness
- ✅ Unreadable stored values (type changed, key rotated away) fall back to the default with an error logged and an
  *Unreadable* badge in the admin, instead of breaking every read.
- ✅ A size cap on stored values (`DIALS_MAX_VALUE_BYTES`), since the whole snapshot lives in the cache.
- ✅ Invalid locked values (bad env var) fail the system checks at startup, not on the first read.
- ✅ Read-your-own-writes inside a transaction, tracked per thread and tied to that transaction's commit hook.
- ✅ Stale admin forms are rejected (per-dial revision check) instead of reverting a colleague's change.
- ✅ Reads return copies, so a caller cannot mutate the cached snapshot or a default.
- ✅ Encrypted tokens are decrypted only for the dial they belong to and are masked even for removed dials.

### Scopes and targeting (later)
- 🗓 Values per site, per tenant and per user through a pluggable scope resolver.
- 🗓 Boolean flags with percentage rollout and segments. This overlaps with waffle and Unleash; it will be kept small.
