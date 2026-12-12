"""System checks: bad defaults, encryption setup, cache backends that cannot invalidate across processes, orphans."""

from __future__ import annotations

from django.conf import settings
from django.core import checks
from django.core.exceptions import ValidationError
from django.db import DatabaseError

from . import encryption
from .conf import dials_settings
from .registry import registry
from .store import env_var_name, store

LOCAL_ONLY_CACHES = ('django.core.cache.backends.locmem.LocMemCache', 'django.core.cache.backends.dummy.DummyCache')


@checks.register('dials')
def check_schema(app_configs=None, **kwargs):
    errors = []
    environments = {dials_settings.ENVIRONMENT} | {e for d in registry.dials() for e in d.env_defaults}
    for dial in registry.dials():
        for env in sorted(environments):
            try:
                dial.clean(dial.get_default(env))
            except ValidationError as exc:
                errors.append(
                    checks.Error(
                        f'Default of {dial.key} for environment {env or "(any)"!r} is invalid: '
                        f'{"; ".join(exc.messages)}',
                        id='dials.E001',
                    )
                )
    for override_key in dials_settings.OVERRIDES:
        if not registry.has_dial(override_key):
            errors.append(checks.Error(f'DIALS_OVERRIDES names unknown dial {override_key!r}.', id='dials.E002'))
    for dial in registry.dials():
        try:
            store._get_locked(dial)
        except ValidationError as exc:
            errors.append(
                checks.Error(
                    f'Locked value of {dial.key} (from {env_var_name(dial)} or DIALS_OVERRIDES) is invalid: '
                    f'{"; ".join(exc.messages)}',
                    id='dials.E004',
                )
            )
    encrypted = [d.key for d in registry.dials() if d.encrypted]
    if encrypted and not encryption.is_available():
        errors.append(
            checks.Error(
                f'{len(encrypted)} encrypted dial(s) need the cryptography package.',
                hint='pip install "django-dials[encryption]"',
                id='dials.E003',
            )
        )
    elif encrypted and encryption.uses_derived_key():
        errors.append(
            checks.Warning(
                'Encrypted dials use a key derived from SECRET_KEY; rotating SECRET_KEY will make them unreadable.',
                hint='Set DIALS_ENCRYPTION_KEYS to a list of Fernet keys (newest first).',
                id='dials.W001',
            )
        )
    return errors


@checks.register('dials', checks.Tags.caches)
def check_cache(app_configs=None, **kwargs):
    backend = settings.CACHES.get(dials_settings.CACHE_ALIAS, {}).get('BACKEND', '')
    if backend in LOCAL_ONLY_CACHES and not settings.DEBUG:
        return [
            checks.Warning(
                f'DIALS_CACHE_ALIAS {dials_settings.CACHE_ALIAS!r} uses {backend.rsplit(".", 1)[-1]}, '
                'which is per-process: '
                'other workers will not see changes until restarted.',
                hint='Point DIALS_CACHE_ALIAS at a shared cache (Redis, Memcached, database).',
                id='dials.W002',
            )
        ]
    return []


@checks.register('dials', checks.Tags.database, deploy=True)
def check_orphans(app_configs=None, databases=None, **kwargs):
    if not databases:
        return []
    from .models import DialValue

    try:
        keys = set(DialValue.objects.values_list('key', flat=True))
    except DatabaseError:
        return []
    orphans = sorted(k for k in keys if not registry.has_dial(k))
    if not orphans:
        return []
    return [
        checks.Warning(
            f'{len(orphans)} stored dial(s) have no declaration: {", ".join(orphans[:10])}',
            hint='Remove them with `manage.py dials prune`, or restore the declarations.',
            id='dials.W003',
        )
    ]
