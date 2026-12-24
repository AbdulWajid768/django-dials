"""Value resolution, caching and writes.

Reads: one in-memory snapshot per process, refreshed when a shared version stamp in the Django cache changes
(checked at most every ``LOCAL_CACHE_TTL`` seconds). A refresh reads one cached snapshot or runs one query.
Writes: one transaction per batch, an audit row per change, and a version bump on commit.
"""

from __future__ import annotations

import asyncio
import json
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
from django.db import DatabaseError, IntegrityError, connection, connections, transaction

from . import encryption
from .conf import dials_settings
from .exceptions import DialLockedError, DialsDecryptionError
from .fields import Dial, copy_value, same_value
from .registry import registry
from .signals import dial_changed

logger = logging.getLogger('django_dials')

SNAPSHOT_TIMEOUT = 24 * 60 * 60
_MISSING = object()
UNREADABLE_ERRORS = (ValidationError, DialsDecryptionError, TypeError, ValueError)


@dataclass(frozen=True)
class DialState:
    """Everything known about a dial's current value, for the admin, CLI and API."""

    dial: Dial
    value: Any
    source: str  # test-override | locked-env | locked-settings | database | env-default | default | unreadable
    default: Any
    environment: str
    error: str = ''
    stored_environment: str | None = None
    updated_at: datetime | None = None
    updated_by: str = ''
    revision: int | None = None

    @property
    def is_locked(self) -> bool:
        return self.source.startswith('locked')

    @property
    def is_modified(self) -> bool:
        return self.source in ('database', 'unreadable')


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
        # Set when a cache call failed: the stamp may have missed a write, so it is replaced once the cache is back.
        self._stamp_suspect = False
        # Per thread: between a write and the end of its transaction, reads come from the thread's own view
        # (``hook`` is that transaction's on_commit callback, ``snapshot`` the memoised view).
        self._local = threading.local()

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
                return copy_value(layer[key])
        locked = self._get_locked(dial)
        if locked is not _MISSING:
            return copy_value(locked)
        state = self._uncommitted_snapshot() or self._ensure_fresh()
        cached = state.values.get(key, _MISSING)
        if cached is _MISSING:
            cached = self._decode_or_default(dial, state.stored[key]) if key in state.stored else dial.get_default()
            state.values[key] = cached
        return copy_value(cached)

    def get_many(self, keys: Iterable[str]) -> dict[str, Any]:
        return {key: self.get(key) for key in keys}

    def describe(
        self, key: str, rows: Mapping[tuple[str, str], Any] | None = None, environment: str | None = None
    ) -> DialState:
        """Full state of a dial, read from the database (not the cache) so the admin is never stale."""
        from .models import DialValue

        dial = registry.get_dial(key)
        env = dials_settings.ENVIRONMENT if environment is None else environment
        default = dial.get_default(env)
        base = {'dial': dial, 'default': default, 'environment': env}
        for layer in reversed(self._test_overrides):
            if key in layer:
                return DialState(value=layer[key], source='test-override', **base)
        locked = self._get_locked(dial)
        if locked is not _MISSING:
            source = 'locked-env' if _env_var_value(dial) is not None else 'locked-settings'
            return DialState(value=locked, source=source, **base)
        if rows is None:
            rows = {(r.key, r.environment): r for r in DialValue.objects.filter(key=key, environment__in=['', env])}
        row = _effective_row(rows, key, env)
        if row is not None:
            try:
                value = self._decode(dial, row.value)
            except UNREADABLE_ERRORS as exc:
                return DialState(
                    value=default, source='unreadable', error=str(exc), stored_environment=row.environment, **base
                )
            return DialState(
                value=value,
                source='database',
                stored_environment=row.environment,
                updated_at=row.updated_at,
                updated_by=row.updated_by_repr,
                revision=row.revision,
                **base,
            )
        source = 'env-default' if env and env in dial.env_defaults else 'default'
        return DialState(value=default, source=source, **base)

    def describe_many(self, keys: Iterable[str], environment: str | None = None) -> dict[str, DialState]:
        from .models import DialValue

        keys = list(keys)
        env = dials_settings.ENVIRONMENT if environment is None else environment
        rows = {(r.key, r.environment): r for r in DialValue.objects.filter(key__in=keys, environment__in=['', env])}
        return {key: self.describe(key, rows=rows, environment=env) for key in keys}

    def _decode(self, dial: Dial, stored: Any) -> Any:
        if encryption.is_encrypted(stored):
            if not (dial.encrypted or dial.secret):
                raise DialsDecryptionError(f'{dial.key} is not an encrypted dial but holds an encrypted token.')
            try:
                stored = encryption.decrypt(stored)
            except Exception as exc:  # noqa: BLE001 - cryptography's InvalidToken, or a missing dependency
                msg = f'{dial.key} cannot be decrypted with the configured DIALS_ENCRYPTION_KEYS.'
                raise DialsDecryptionError(msg) from exc
        return None if stored is None else dial.deserialize(stored)

    def _decode_or_default(self, dial: Dial, stored: Any) -> Any:
        """Decode for the read path: a row the current code cannot read logs an error and yields the default."""
        try:
            return self._decode(dial, stored)
        except UNREADABLE_ERRORS as exc:
            logger.error(f'django-dials: stored value of {dial.key} is unreadable, using the default: {exc}')
            return dial.get_default()

    def _encode(self, dial: Dial, value: Any) -> Any:
        stored = None if value is None else dial.serialize(value)
        if encryption.is_encrypted(stored) and not dial.encrypted:
            raise ValidationError({dial.key: 'This value has the shape of an encrypted token and cannot be stored.'})
        try:
            size = len(json.dumps(stored, allow_nan=False))
        except (TypeError, ValueError) as exc:
            raise ValidationError({dial.key: f'Value cannot be stored as JSON: {exc}'}) from exc
        if size > dials_settings.MAX_VALUE_BYTES:
            raise ValidationError(
                {dial.key: f'Value is {size:,} bytes; dials allow at most {dials_settings.MAX_VALUE_BYTES:,}.'}
            )
        return encryption.encrypt(stored) if dial.encrypted else stored

    def _get_locked(self, dial: Dial) -> Any:
        key = dial.key
        if key in self._locked:
            return self._locked[key]
        value = _MISSING
        raw = _env_var_value(dial)
        if raw is not None:
            value = dial.clean(dial.parse_string(raw))
        elif key in dials_settings.OVERRIDES:
            value = dial.clean(dials_settings.OVERRIDES[key])
        self._locked[key] = value
        return value

    # -- freshness -------------------------------------------------------------------------------------------------

    def _ensure_fresh(self) -> _Snapshot:
        state = self._state
        if state is not None and time.monotonic() - self._checked_at < dials_settings.LOCAL_CACHE_TTL:
            return state
        if not self._lock.acquire(blocking=state is None):
            return state  # another thread is refreshing; serve the current snapshot meanwhile
        try:
            state = self._state
            if state is None or time.monotonic() - self._checked_at >= dials_settings.LOCAL_CACHE_TTL:
                state = self._refresh(state)
                self._state, self._checked_at = state, time.monotonic()
            return state
        finally:
            self._lock.release()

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
            # Inside a transaction the rows may predate the version bump; let a reader outside one fill the cache.
            if version and not connection.in_atomic_block:
                self._write_cached_snapshot(version, stored)
        return _Snapshot(stored, version, {})

    def _read_version(self) -> str | None:
        try:
            if self._stamp_suspect:
                return self._bump_version()
            version = self._cache.get(self._version_key())
            if version is None:
                version = uuid.uuid4().hex
                if not self._cache.add(self._version_key(), version, None):
                    version = self._cache.get(self._version_key()) or version
            return version
        except Exception:  # noqa: BLE001 - a cache outage must not take the app down
            self._stamp_suspect = True
            logger.warning('django-dials: cache unavailable, reading dials from the database', exc_info=True)
            return None

    def _bump_version(self) -> str:
        version = uuid.uuid4().hex
        self._stamp_suspect = False  # before the call, so another thread's failure meanwhile is not forgotten
        try:
            self._cache.set(self._version_key(), version, None)
        except Exception:
            self._stamp_suspect = True
            raise
        return version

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

    def _query_db(self) -> dict[str, Any] | None:
        from .models import DialValue

        env = dials_settings.ENVIRONMENT
        qs = DialValue.objects.filter(environment__in=['', env])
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

    def _uncommitted_snapshot(self) -> _Snapshot | None:
        """This thread's own view while its transaction holds uncommitted dial writes; None otherwise."""
        hook = getattr(self._local, 'hook', None)
        if hook is None:
            return None
        # The hook leaves run_on_commit when its transaction (or savepoint) commits or rolls back.
        if not connection.in_atomic_block or not any(entry[1] is hook for entry in connection.run_on_commit):
            self._local.hook, self._local.snapshot = None, None
            return None
        snapshot = getattr(self._local, 'snapshot', None)
        if snapshot is None:
            stored = self._query_db()
            snapshot = self._local.snapshot = _Snapshot(stored or {}, None, {})
        return snapshot

    def invalidate(self) -> None:
        """Force every process to reload: bump the shared version and drop the local snapshot."""
        try:
            self._bump_version()
        except Exception:  # noqa: BLE001
            logger.warning('django-dials: could not bump the cache version; retrying on the next read', exc_info=True)
        self.clear_local()

    def clear_local(self) -> None:
        with self._lock:
            self._state, self._checked_at, self._locked = None, 0.0, {}
        self._local.snapshot = None

    # -- writes ----------------------------------------------------------------------------------------------------

    def set(self, key: str, value: Any, **kwargs: Any) -> bool:
        return bool(self.set_many({key: value}, **kwargs))

    def set_many(self, values: Mapping[str, Any], *, _action: str = 'set', **kwargs: Any) -> list[str]:
        """Validate and store several dials atomically. Returns the keys that actually changed."""
        return self.apply(values, (), _action=_action, **kwargs)

    def reset(self, key: str, **kwargs: Any) -> bool:
        return bool(self.reset_many([key], **kwargs))

    def reset_many(self, keys: Iterable[str], **kwargs: Any) -> list[str]:
        return self.apply({}, keys, **kwargs)

    def apply(
        self,
        values: Mapping[str, Any],
        resets: Iterable[str],
        *,
        user: Any = None,
        reason: str = '',
        source: str = 'code',
        environment: str | None = None,
        _action: str = 'set',
    ) -> list[str]:
        """Reset and set dials as one atomic change, validated once against the state it leads to."""
        env = self._write_environment(environment)
        resets = [key for key in resets if key not in values]
        for key in [*resets, *values]:
            if key in values or registry.has_dial(key):  # rows of removed dials can still be reset
                dial = registry.get_dial(key)
                if self._get_locked(dial) is not _MISSING:
                    raise DialLockedError(f'{key} is locked by {env_var_name(dial)} or DIALS_OVERRIDES.')
        cleaned: dict[str, Any] = {}
        errors: dict[str, list[ValidationError]] = {}
        for key, raw in values.items():
            try:
                cleaned[key] = registry.get_dial(key).clean(raw)
            except ValidationError as exc:
                errors[key] = exc.error_list
        if errors:
            raise ValidationError(dict(errors))
        for key, value in cleaned.items():
            self._encode(registry.get_dial(key), value)  # size and shape checks before any row is touched
        with transaction.atomic():
            doomed, fallbacks = self._plan_resets(resets, env)
            self._validate_groups({**fallbacks, **cleaned}, env)
            audit = {'user': user, 'reason': reason, 'source': source}
            changed = self._delete_rows(doomed, **audit)
            changed += self._write(cleaned, environment=env, action=_action, **audit)
            self._on_commit(changed, env, user, source, reason, new_values={**fallbacks, **cleaned})
        return [dial.key for dial, _ in changed]

    def _plan_resets(self, keys: list[str], environment: str) -> tuple[dict[str, list[Any]], dict[str, Any]]:
        """Return ({key: rows to delete, the one in effect first}, {key: value in effect afterwards})."""
        from .models import DialValue

        if not keys:
            return {}, {}
        current = dials_settings.ENVIRONMENT
        rows = self._rows_for_update(keys, environment)
        if environment:  # the global rows stay, and show through once the environment's own are gone
            rows.update({(r.key, ''): r for r in DialValue.objects.filter(key__in=keys, environment='')})
        doomed: dict[str, list[Any]] = {}
        fallbacks: dict[str, Any] = {}
        for key in keys:
            if environment:
                row = rows.get((key, environment))
                targets = [] if row is None else [row]
            else:
                candidates = [rows.get((key, env)) for env in dict.fromkeys([current, ''])]
                targets = [row for row in candidates if row is not None]
                if dials_settings.SCOPE_VALUES_BY_ENVIRONMENT:
                    targets = targets[:1]  # an explicit global reset; other rows belong to their environments
            if targets:
                doomed[key] = targets
            if registry.has_dial(key):
                dial = registry.get_dial(key)
                left = {k: r for k, r in rows.items() if r not in targets}
                row = _effective_row(left, key, environment or current)
                fallbacks[key] = (
                    dial.get_default(environment or None) if row is None else self._decode_or_default(dial, row.value)
                )
        return doomed, fallbacks

    def _delete_rows(
        self, doomed: Mapping[str, list[Any]], *, user: Any, reason: str, source: str
    ) -> list[tuple[Dial, Any]]:
        changed: list[tuple[Dial, Any]] = []
        for key, rows in doomed.items():
            old_stored = rows[0].value
            for row in rows:
                self.delete_row(row, user=user, reason=reason, source=source)
            if registry.has_dial(key):
                dial = registry.get_dial(key)
                changed.append((dial, self._decode_or_default(dial, old_stored)))
        return changed

    def delete_row(self, row: Any, *, user: Any = None, reason: str = '', source: str = 'code') -> None:
        """Delete one stored row and record it. The caller owns the transaction and the invalidation."""
        from .models import DialChange

        DialChange.objects.create(
            key=row.key,
            environment=row.environment,
            action=DialChange.Action.RESET,
            old_value=row.value,
            new_value=None,
            changed_by=_user_or_none(user),
            changed_by_repr=_user_repr(user),
            source=source,
            reason=reason,
        )
        row.delete()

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
            _action=DialChange.Action.ROLLBACK,
        )

    def _write_environment(self, environment: str | None) -> str:
        if environment is not None:
            return environment.strip().lower()
        return dials_settings.ENVIRONMENT if dials_settings.SCOPE_VALUES_BY_ENVIRONMENT else ''

    def _rows_for_update(self, keys: list[str], environment: str) -> dict[tuple[str, str], Any]:
        """Lock the rows a write may touch: the requested environment's, and the current one's when they shadow."""
        from .models import DialValue

        envs = {environment, dials_settings.ENVIRONMENT} if environment == '' else {environment}
        qs = DialValue.objects.select_for_update().filter(key__in=keys, environment__in=list(envs))
        return {(r.key, r.environment): r for r in qs}

    def _validate_groups(self, proposed_values: Mapping[str, Any], environment: str) -> None:
        by_group: dict[type, dict[str, Any]] = {}
        for key, value in proposed_values.items():
            dial = registry.get_dial(key)
            by_group.setdefault(dial.group, {})[dial.name] = value
        for group, proposed in by_group.items():
            others = [d.key for name, d in group._meta.dials.items() if name not in proposed]
            states = self.describe_many(others, environment=environment or None)
            current = {registry.get_dial(k).name: s.value for k, s in states.items()}
            group.clean({**current, **proposed})

    def _write(
        self, cleaned: Mapping[str, Any], *, user: Any, reason: str, source: str, environment: str, action: str
    ) -> list[tuple[Dial, Any]]:
        from .models import DialChange

        changed: list[tuple[Dial, Any]] = []
        rows = self._rows_for_update(list(cleaned), environment)
        for key, value in cleaned.items():
            dial = registry.get_dial(key)
            # A global write lands on the row that is actually in effect, so it never hides behind an env row.
            row = _effective_row(rows, key, dials_settings.ENVIRONMENT) if environment == '' else None
            row = row or rows.get((key, environment))
            inserted = False
            if row is None:
                row, inserted = self._insert_or_lock(key, environment, self._encode(dial, value), user)
            row_env = row.environment
            old_stored = None if inserted else row.value
            try:
                old_value = _MISSING if inserted else self._decode(dial, old_stored)
            except UNREADABLE_ERRORS:
                old_value = _MISSING  # an unreadable row is always overwritten
            if old_value is not _MISSING and same_value(old_value, value) and action != 'rollback':
                continue
            stored = row.value if inserted else self._encode(dial, value)
            if not inserted:
                row.value, row.revision = stored, row.revision + 1
                row.updated_by, row.updated_by_repr = _user_or_none(user), _user_repr(user)
                row.save(update_fields=['value', 'revision', 'updated_by', 'updated_by_repr', 'updated_at'])
            DialChange.objects.create(
                key=key,
                environment=row_env,
                action=action,
                old_value=old_stored,
                new_value=stored,
                changed_by=_user_or_none(user),
                changed_by_repr=_user_repr(user),
                source=source,
                reason=reason,
            )
            changed.append((dial, None if old_value is _MISSING else old_value))
        return changed

    def _insert_or_lock(self, key: str, environment: str, stored: Any, user: Any) -> tuple[Any, bool]:
        """Insert the first row for a key, or lock the one another transaction inserted first: (row, inserted)."""
        from .models import DialValue

        for last_try in (False, True):
            try:
                with transaction.atomic():
                    row = DialValue.objects.create(
                        key=key,
                        environment=environment,
                        value=stored,
                        updated_by=_user_or_none(user),
                        updated_by_repr=_user_repr(user),
                    )
                    return row, True
            except IntegrityError:
                row = DialValue.objects.select_for_update().filter(key=key, environment=environment).first()
                if row is not None:
                    return row, False
                if last_try:  # not a race: the insert itself is invalid
                    raise
        raise AssertionError('unreachable')

    def _on_commit(
        self,
        changed: list[tuple[Dial, Any]],
        environment: str,
        user: Any,
        source: str,
        reason: str,
        new_values: Mapping[str, Any],
    ) -> None:
        if not changed:
            return

        def after_commit() -> None:
            self._local.hook = None
            self.invalidate()
            for dial, old in changed:
                responses = dial_changed.send_robust(
                    sender=dial.group,
                    key=dial.key,
                    old_value=old,
                    new_value=new_values[dial.key],
                    environment=environment,
                    user=user,
                    source=source,
                    reason=reason,
                )
                for receiver, response in responses:
                    if isinstance(response, Exception):
                        logger.error(f'django-dials: dial_changed receiver {receiver!r} failed', exc_info=response)

        self._local.hook, self._local.snapshot = after_commit, None
        transaction.on_commit(after_commit)

    # -- test overrides --------------------------------------------------------------------------------------------

    def push_overrides(self, values: Mapping[str, Any]) -> None:
        layer = {}
        for key, value in values.items():
            layer[key] = registry.get_dial(key).clean(value)
        self._test_overrides.append(layer)

    def pop_overrides(self) -> None:
        self._test_overrides.pop()


def _effective_row(rows: Mapping[tuple[str, str], Any], key: str, environment: str) -> Any:
    """The row a read resolves to: the current environment's, else the global one."""
    row = rows.get((key, environment)) if environment else None
    return row if row is not None else rows.get((key, ''))


def env_var_name(dial: Dial) -> str:
    return f'{dials_settings.ENV_VAR_PREFIX}{dial.key.replace(".", "__").upper()}'


def _env_var_value(dial: Dial) -> str | None:
    return os.environ.get(env_var_name(dial)) if dials_settings.ENV_VAR_OVERRIDES else None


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
