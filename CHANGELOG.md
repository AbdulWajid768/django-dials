# Changelog

## 0.1.0.dev0 (unreleased)

- Typed dial classes (18 built-in types), class-based groups with autodiscovery, cross-field validation.
- In-process snapshot cache with a shared version stamp; last-known-good fallback; async-safe loading.
- Audit trail (who/when/old/new/reason/source) with rollback; `dial_changed` signal.
- Per-environment defaults and values; env-var and settings locks.
- Fernet encryption at rest with key rotation.
- Grouped admin with search, status badges, reset, history and export.
- `manage.py dials` CLI, constance importer, `override_dials`, template tag and context processor.
