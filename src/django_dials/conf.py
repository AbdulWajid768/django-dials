"""Package settings, read lazily from ``django.conf.settings`` with ``DIALS_`` prefixed names."""

from __future__ import annotations

from typing import Any

from django.conf import settings as django_settings

DEFAULTS: dict[str, Any] = {
    # Name of the running environment, e.g. 'local', 'dev', 'stage', 'prod'. Selects env_defaults and env-scoped rows.
    'ENVIRONMENT': '',
    # When True, values saved in the admin/CLI apply only to the current ENVIRONMENT (useful with a shared database).
    'SCOPE_VALUES_BY_ENVIRONMENT': False,
    # Django cache alias used for the shared version stamp and snapshot.
    'CACHE_ALIAS': 'default',
    'CACHE_PREFIX': 'dials',
    # Seconds a process trusts its in-memory snapshot before re-checking the shared version stamp.
    'LOCAL_CACHE_TTL': 1.0,
    # Fernet keys (newest first) for encrypted dials. Empty means derive one from SECRET_KEY.
    'ENCRYPTION_KEYS': [],
    # Read locked overrides from environment variables named <ENV_VAR_PREFIX><NAMESPACE>__<NAME>.
    'ENV_VAR_OVERRIDES': True,
    'ENV_VAR_PREFIX': 'DIALS_',
    # Locked overrides from code: {'billing.trial_days': 30}.
    'OVERRIDES': {},
    # Module name autodiscovered in every installed app.
    'AUTODISCOVER_MODULE': 'dials',
}


class DialsSettings:
    def __getattr__(self, name: str) -> Any:
        if name not in DEFAULTS:
            raise AttributeError(name)
        return getattr(django_settings, f'DIALS_{name}', DEFAULTS[name])


dials_settings = DialsSettings()
