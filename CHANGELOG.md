# Changelog

## 0.1.0.dev0 (unreleased)

- Migration from django-constance: `manage.py dials from-constance` generates a `dials.py` from `CONSTANCE_CONFIG`
  (groups from `CONSTANCE_CONFIG_FIELDSETS`, types from defaults and `CONSTANCE_ADDITIONAL_FIELDS`);
  `import-constance` reads through the installed constance package, so every backend works, and skips values equal
  to the default; `django_dials.compat.constance` offers a drop-in `config` and `override_config`.
- Documentation split into `docs/` (getting started, defining dials, reading and writing, admin, environments,
  encryption, caching, CLI, testing, constance migration, settings reference).

Review fixes (before the first release):

- Reads: values returned by `get()` are copies, so callers cannot mutate the cached snapshot or a default;
  unreadable rows (changed type, rotated-away key, foreign token) fall back to the default and show as
  *Unreadable* in the admin; a thread that wrote inside a transaction reads its own view until it ends, keyed
  to that transaction's commit hook; the cached snapshot is never written from inside a transaction; readers
  are served the current snapshot while another thread refreshes.
- Writes: a global write or reset targets the row actually in effect, so an environment-scoped row can no
  longer shadow it; resets go through the group's cross-dial `clean()`; concurrent first writes no longer
  raise `IntegrityError`; `dials.set` returns whether anything changed; `action` is no longer a public kwarg;
  a `DIALS_MAX_VALUE_BYTES` cap and a reserved-shape check guard every stored value.
- Admin: hidden revision fields reject a stale form instead of silently reverting a colleague's change;
  untouched nullable, multi-line and millisecond datetime fields no longer produce spurious audit rows;
  `{}` and `[]` are valid JSON values; tokens of removed dials are masked; export honours per-group view
  permissions.
- Types: an overriding declaration in a subclass now replaces the inherited dial; NaN/infinity rejected;
  naive datetimes use `TIME_ZONE`, not the request's active zone; `JSONDial` stores a `str` as a JSON string
  and parses text only from text sources (CLI, env vars); environment names are normalised; dial names
  `reason`/`clean`/`dial`/`as_dict` and namespaces `history`/`export` are rejected at import.
- Environment: resolved from `DIALS_ENVIRONMENT`, `settings.ENVIRONMENT`, `$DIALS_ENVIRONMENT`, `$ENVIRONMENT`.
- Encryption: keys derived from `SECRET_KEY` also try `SECRET_KEY_FALLBACKS`; `rotate-keys` rotates history
  rows in short transactions.
- Signals: `dial_changed` uses `send_robust`; a failing receiver is logged, not raised after commit.

- Typed dial classes (18 built-in types), class-based groups with autodiscovery, cross-field validation.
- In-process snapshot cache with a shared version stamp; last-known-good fallback; async-safe loading.
- Audit trail (who/when/old/new/reason/source) with rollback; `dial_changed` signal.
- Per-environment defaults and values; env-var and settings locks.
- Fernet encryption at rest with key rotation.
- Grouped admin with search, status badges, reset, history and export.
- `manage.py dials` CLI, constance importer, `override_dials`, template tag and context processor.
