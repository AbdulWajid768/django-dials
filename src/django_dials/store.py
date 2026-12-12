"""Value resolution, caching and writes.

Reads: one in-memory snapshot per process, refreshed when a shared version stamp in the Django cache changes
(checked at most every ``LOCAL_CACHE_TTL`` seconds). A refresh reads one cached snapshot or runs one query.
Writes: one transaction per batch, an audit row per change, and a version bump on commit.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.core.cache import caches
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, connections, transaction

from . import encryption
from .conf import dials_settings
from .exceptions import DialLockedError
from .fields import Dial
from .registry import registry
from .signals import dial_changed

logger = logging.getLogger('django_dials')

SNAPSHOT_TIMEOUT = 24 * 60 * 60
_MISSING = object()


@dataclass(frozen=True)
class DialState:
    """Everything known about a dial's current value, for the admin, CLI and API."""

    dial: Dial
    value: Any
    source: str  # 'test-override' | 'locked-env' | 'locked-settings' | 'database' | 'env-default' | 'default'
    default: Any
    environment: str
    stored_environment: str | None = None
    updated_at: datetime | None = None
    updated_by: str = ''
    revision: int | None = None

    @property
    def is_locked(self) -> bool:
        return self.source.startswith('locked')

    @property
    def is_modified(self) -> bool:
        return self.source == 'database'


@dataclass
class _Snapshot:
    stored: dict[str, Any]  # key -> stored JSON (possibly encrypted)
    version: str | None
    values: dict[str, Any]  # key -> decoded Python value, memoised per snapshot


class DialStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._state: _Snapshot | None = None
        self._checked_at = 0.0
        self._locked: dict[str, Any] = {}
        self._test_overrides: list[dict[str, Any]] = []
        # True between a write and its commit: reads then bypass every cache so the writer sees its own change.
        self._uncommitted = False

    # -- cache keys ------------------------------------------------------------------------------------------------

    @property
    def _cache(self):
        return caches[dials_settings.CACHE_ALIAS]

    def _version_key(self) -> str:
        return f'{dials_settings.CACHE_PREFIX}:version'

    def _snapshot_key(self, version: str) -> str:
        return f'{dials_settings.CACHE_PREFIX}:snapshot:{dials_settings.ENVIRONMENT}:{version}'

    # -- reads -----------------------------------------------------------------------------------------------------

    def get(self, key: str) -> Any:
        dial = registry.get_dial(key)
        for layer in reversed(self._test_overrides):
            if key in layer:
                return layer[key]
        locked = self._get_locked(dial)
        if locked is not _MISSING:
            return locked
        if self._uncommitted:
            stored = self._run_db(lambda: self._query_db(key))
            if stored is not None:
                return self._decode(dial, stored[key]) if key in stored else dial.get_default()
        state = self._ensure_fresh()
        cached = state.values.get(key, _MISSING)
        if cached is not _MISSING:
            return cached
        value = self._decode(dial, state.stored[key]) if key in state.stored else dial.get_default()
        state.values[key] = value
        return value

    def get_many(self, keys: Iterable[str]) -> dict[str, Any]:
        return {key: self.get(key) for key in keys}

    def describe(self, key: str, rows: Mapping[tuple[str, str], Any] | None = None) -> DialState:
        """Full state of a dial, read from the database (not the cache) so the admin is never stale."""
        from .models import DialValue

        dial = registry.get_dial(key)
        env = dials_settings.ENVIRONMENT
        default = dial.get_default()
        base = {'dial': dial, 'default': default, 'environment': env}
        for layer in reversed(self._test_overrides):
            if key in layer:
                return DialState(value=layer[key], source='test-override', **base)
        locked = self._get_locked(dial)
        if locked is not _MISSING:
            source = 'locked-settings' if key in dials_settings.OVERRIDES else 'locked-env'
            return DialState(value=locked, source=source, **base)
        if rows is None:
            rows = {(r.key, r.environment): r for r in DialValue.objects.filter(key=key, environment__in=['', env])}
        row = rows.get((key, env)) if env else None
        row = row or rows.get((key, ''))
        if row is not None:
            return DialState(
                value=self._decode(dial, row.value),
                source='database',
                stored_environment=row.environment,
                updated_at=row.updated_at,
                updated_by=row.updated_by_repr,
                revision=row.revision,
                **base,
            )
        source = 'env-default' if env and env in dial.env_defaults else 'default'
        return DialState(value=default, source=source, **base)

    def describe_many(self, keys: Iterable[str]) -> dict[str, DialState]:
        from .models import DialValue

        keys = list(keys)
        env = dials_settings.ENVIRONMENT
        rows = {(r.key, r.environment): r for r in DialValue.objects.filter(key__in=keys, environment__in=['', env])}
        return {key: self.describe(key, rows=rows) for key in keys}

    def _decode(self, dial: Dial, stored: Any) -> Any:
        if encryption.is_encrypted(stored):
            stored = encryption.decrypt(stored)
        return None if stored is None else dial.deserialize(stored)

    def _encode(self, dial: Dial, value: Any) -> Any:
        stored = None if value is None else dial.serialize(value)
        return encryption.encrypt(stored) if dial.encrypted else stored

    def _get_locked(self, dial: Dial) -> Any:
        key = dial.key
        if key in self._locked:
            return self._locked[key]
        value = _MISSING
        if key in dials_settings.OVERRIDES:
            value = dial.clean(dials_settings.OVERRIDES[key])
        elif dials_settings.ENV_VAR_OVERRIDES:
            raw = os.environ.get(env_var_name(dial))
            if raw is not None:
                value = dial.clean(dial.parse_string(raw))
        self._locked[key] = value
        return value

    # -- freshness -------------------------------------------------------------------------------------------------

    def _ensure_fresh(self) -> _Snapshot:
        state = self._state
        if state is not None and time.monotonic() - self._checked_at < dials_settings.LOCAL_CACHE_TTL:
            return state
        with self._lock:
            state = self._state
            if state is None or time.monotonic() - self._checked_at >= dials_settings.LOCAL_CACHE_TTL:
                state = self._refresh(state)
                self._state, self._checked_at = state, time.monotonic()
            return state

    def _refresh(self, current: _Snapshot | None) -> _Snapshot:
        version = self._read_version()
        if version is not None and current is not None and version == current.version:
            return current
        stored = self._read_cached_snapshot(version) if version else None
        if stored is None:
            stored = self._load_from_db()
            if stored is None:
                # Keep the last known good values (retried after the TTL); with none yet, defaults apply.
                return _Snapshot(current.stored if current else {}, None, current.values if current else {})
            if version:
                self._write_cached_snapshot(version, stored)
        return _Snapshot(stored, version, {})

    def _read_version(self) -> str | None:
        try:
            version = self._cache.get(self._version_key())
            if version is None:
                version = uuid.uuid4().hex
                if not self._cache.add(self._version_key(), version, None):
                    version = self._cache.get(self._version_key()) or version
            return version
        except Exception:  # noqa: BLE001 - a cache outage must not take the app down
            logger.warning('django-dials: cache unavailable, reading dials from the database', exc_info=True)
            return None

    def _read_cached_snapshot(self, version: str) -> dict[str, Any] | None:
        try:
            return self._cache.get(self._snapshot_key(version))
        except Exception:  # noqa: BLE001
            return None

    def _write_cached_snapshot(self, version: str, snapshot: dict[str, Any]) -> None:
        try:
            self._cache.set(self._snapshot_key(version), snapshot, SNAPSHOT_TIMEOUT)
        except Exception:  # noqa: BLE001
            logger.warning('django-dials: could not cache the dial snapshot', exc_info=True)

    def _load_from_db(self) -> dict[str, Any] | None:
        return self._run_db(self._query_db)

    def _run_db(self, fn: Callable[[], Any]) -> Any:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return fn()

        # Inside an event loop the ORM refuses to run; do the query on a worker thread.
        def in_thread() -> Any:
            try:
                return fn()
            finally:
                connections.close_all()  # only this worker thread's connections

        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(in_thread).result()

    def _query_db(self, key: str | None = None) -> dict[str, Any] | None:
        from .models import DialValue

        env = dials_settings.ENVIRONMENT
        qs = DialValue.objects.filter(environment__in=['', env])
        if key is not None:
            qs = qs.filter(key=key)
        # A savepoint keeps a failed query (e.g. table not migrated yet) from aborting the caller's transaction.
        guard = transaction.atomic() if connection.in_atomic_block else nullcontext()
        try:
            with guard:
                rows = list(qs.values_list('key', 'environment', 'value'))
        except DatabaseError:
            logger.warning('django-dials: could not load dials from the database', exc_info=True)
            return None
        snapshot: dict[str, Any] = {}
        for key, _env, value in sorted(rows, key=lambda r: r[1] != ''):  # env-scoped rows win
            snapshot[key] = value
        return snapshot

    def invalidate(self) -> None:
        """Force every process to reload: bump the shared version and drop the local snapshot."""
        try:
            self._cache.set(self._version_key(), uuid.uuid4().hex, None)
        except Exception:  # noqa: BLE001
            logger.warning('django-dials: could not bump the cache version; other processes may lag', exc_info=True)
        self.clear_local()

    def clear_local(self) -> None:
        with self._lock:
            self._state, self._checked_at, self._locked, self._uncommitted = None, 0.0, {}, False

    # -- writes ----------------------------------------------------------------------------------------------------

    def set(self, key: str, value: Any, **kwargs: Any) -> None:
        self.set_many({key: value}, **kwargs)

    def set_many(
        self,
        values: Mapping[str, Any],
        *,
        user: Any = None,
        reason: str = '',
        source: str = 'code',
        environment: str | None = None,
        action: str = 'set',
    ) -> list[str]:
        """Validate and store several dials atomically. Returns the keys that actually changed."""
        env = self._write_environment(environment)
        cleaned: dict[str, Any] = {}
        errors: dict[str, list[ValidationError]] = {}
        for key, raw in values.items():
            dial = registry.get_dial(key)
            if self._get_locked(dial) is not _MISSING:
                raise DialLockedError(f'{key} is locked by {env_var_name(dial)} or DIALS_OVERRIDES.')
            try:
                cleaned[key] = dial.clean(raw)
            except ValidationError as exc:
                errors[key] = exc.error_list
        if errors:
            raise ValidationError({k: v for k, v in errors.items()})
        self._validate_groups(cleaned)
        return self._write(cleaned, user=user, reason=reason, source=source, environment=env, action=action)

    def reset(self, key: str, **kwargs: Any) -> bool:
        return bool(self.reset_many([key], **kwargs))

    def reset_many(
        self,
        keys: Iterable[str],
        *,
        user: Any = None,
        reason: str = '',
        source: str = 'code',
        environment: str | None = None,
    ) -> list[str]:
        from .models import DialChange, DialValue

        env = self._write_environment(environment)
        changed: list[tuple[Dial, Any]] = []
        with transaction.atomic():
            rows = DialValue.objects.select_for_update().filter(key__in=list(keys), environment=env)
            for row in rows:
                dial = registry.get_dial(row.key) if registry.has_dial(row.key) else None
                DialChange.objects.create(
                    key=row.key,
                    environment=env,
                    action=DialChange.Action.RESET,
                    old_value=row.value,
                    new_value=None,
                    changed_by=_user_or_none(user),
                    changed_by_repr=_user_repr(user),
                    source=source,
                    reason=reason,
                )
                row.delete()
                if dial is not None:
                    changed.append((dial, row.value))
            self._on_commit(changed, env, user, source, reason, reset=True)
        return [d.key for d, _ in changed]

    def rollback(self, change_id: int, *, user: Any = None, reason: str = '', source: str = 'admin') -> None:
        """Restore the value a past change set (or the default, if that change was a reset)."""
        from .models import DialChange

        change = DialChange.objects.get(pk=change_id)
        dial = registry.get_dial(change.key)
        reason = reason or f'Rollback to change #{change.pk}'
        if change.new_value is None and change.action == DialChange.Action.RESET:
            self.reset(change.key, user=user, reason=reason, source=source, environment=change.environment)
            return
        value = self._decode(dial, change.new_value)
        self.set_many(
            {change.key: value},
            user=user,
            reason=reason,
            source=source,
            environment=change.environment,
            action=DialChange.Action.ROLLBACK,
        )

    def _write_environment(self, environment: str | None) -> str:
        if environment is not None:
            return environment
        return dials_settings.ENVIRONMENT if dials_settings.SCOPE_VALUES_BY_ENVIRONMENT else ''

    def _validate_groups(self, cleaned: Mapping[str, Any]) -> None:
        by_group: dict[type, dict[str, Any]] = {}
        for key, value in cleaned.items():
            dial = registry.get_dial(key)
            by_group.setdefault(dial.group, {})[dial.name] = value
        for group, proposed in by_group.items():
            others = [d.key for name, d in group._meta.dials.items() if name not in proposed]
            current = {registry.get_dial(k).name: s.value for k, s in self.describe_many(others).items()}
            group.clean({**current, **proposed})

    def _write(
        self, cleaned: Mapping[str, Any], *, user: Any, reason: str, source: str, environment: str, action: str
    ) -> list[str]:
        from .models import DialChange, DialValue

        changed: list[tuple[Dial, Any]] = []
        with transaction.atomic():
            rows = {
                r.key: r
                for r in DialValue.objects.select_for_update().filter(key__in=list(cleaned), environment=environment)
            }
            for key, value in cleaned.items():
                dial = registry.get_dial(key)
                row = rows.get(key)
                old_stored = row.value if row else None
                old_value = self._decode(dial, old_stored) if row else _MISSING
                if row is not None and old_value == value and action != DialChange.Action.ROLLBACK:
                    continue
                stored = self._encode(dial, value)
                if row is None:
                    DialValue.objects.create(
                        key=key,
                        environment=environment,
                        value=stored,
                        updated_by=_user_or_none(user),
                        updated_by_repr=_user_repr(user),
                    )
                else:
                    row.value, row.revision = stored, row.revision + 1
                    row.updated_by, row.updated_by_repr = _user_or_none(user), _user_repr(user)
                    row.save(update_fields=['value', 'revision', 'updated_by', 'updated_by_repr', 'updated_at'])
                DialChange.objects.create(
                    key=key,
                    environment=environment,
                    action=action,
                    old_value=old_stored,
                    new_value=stored,
                    changed_by=_user_or_none(user),
                    changed_by_repr=_user_repr(user),
                    source=source,
                    reason=reason,
                )
                changed.append((dial, None if old_value is _MISSING else old_value))
            self._on_commit(changed, environment, user, source, reason)
        return [d.key for d, _ in changed]

    def _on_commit(
        self,
        changed: list[tuple[Dial, Any]],
        environment: str,
        user: Any,
        source: str,
        reason: str,
        reset: bool = False,
    ) -> None:
        if not changed:
            return
        with self._lock:
            self._uncommitted, self._state = True, None

        def after_commit() -> None:
            self.invalidate()
            for dial, old in changed:
                new = self.get(dial.key) if not reset else dial.get_default()
                dial_changed.send(
                    sender=dial.group,
                    key=dial.key,
                    old_value=old,
                    new_value=new,
                    environment=environment,
                    user=user,
                    source=source,
                    reason=reason,
                )

        transaction.on_commit(after_commit)

    # -- test overrides --------------------------------------------------------------------------------------------

    def push_overrides(self, values: Mapping[str, Any]) -> None:
        layer = {}
        for key, value in values.items():
            layer[key] = registry.get_dial(key).clean(value)
        self._test_overrides.append(layer)

    def pop_overrides(self) -> None:
        self._test_overrides.pop()


def env_var_name(dial: Dial) -> str:
    return f'{dials_settings.ENV_VAR_PREFIX}{dial.key.replace(".", "__").upper()}'


def _user_or_none(user: Any) -> Any:
    return user if getattr(user, 'pk', None) is not None else None


def _user_repr(user: Any) -> str:
    if user is None:
        return ''
    if isinstance(user, str):
        return user[:255]
    get_username = getattr(user, 'get_username', None)
    return (get_username() if callable(get_username) else str(user))[:255]


store = DialStore()
