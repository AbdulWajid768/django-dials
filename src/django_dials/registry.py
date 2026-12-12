"""Process-wide registry of dial groups and dials."""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import TYPE_CHECKING

from .exceptions import DialsConfigurationError, UnknownDialError

if TYPE_CHECKING:
    from .fields import Dial
    from .groups import DialGroup

NAMESPACE_RE = re.compile(r'^[a-z][a-z0-9_]*$')
# Taken by the admin's own routes.
RESERVED_NAMESPACES = frozenset({'history', 'export'})


class Registry:
    def __init__(self) -> None:
        self._groups: dict[str, type[DialGroup]] = {}
        self._dials: dict[str, Dial] = {}

    def register(self, group: type[DialGroup]) -> None:
        namespace = group._meta.namespace
        if not NAMESPACE_RE.match(namespace) or namespace in RESERVED_NAMESPACES:
            raise DialsConfigurationError(
                f'Dial namespace {namespace!r} must match {NAMESPACE_RE.pattern} and not be one of '
                f'{sorted(RESERVED_NAMESPACES)}.'
            )
        existing = self._groups.get(namespace)
        if existing is not None:
            if f'{existing.__module__}.{existing.__qualname__}' == f'{group.__module__}.{group.__qualname__}':
                self.unregister(existing)  # the same module imported again (e.g. a test reload)
            else:
                raise DialsConfigurationError(
                    f'Dial namespace {namespace!r} is used by both {existing.__module__}.{existing.__qualname__} '
                    f'and {group.__module__}.{group.__qualname__}.'
                )
        self._groups[namespace] = group
        for dial in group._meta.dials.values():
            self._dials[dial.key] = dial

    def unregister(self, group: type[DialGroup]) -> None:
        self._groups.pop(group._meta.namespace, None)
        for dial in group._meta.dials.values():
            self._dials.pop(dial.key, None)

    def get_dial(self, key: str) -> Dial:
        try:
            return self._dials[key]
        except KeyError:
            raise UnknownDialError(f'No dial registered as {key!r}.') from None

    def get_group(self, namespace: str) -> type[DialGroup]:
        try:
            return self._groups[namespace]
        except KeyError:
            raise UnknownDialError(f'No dial group registered as {namespace!r}.') from None

    def find_group(self, namespace: str) -> type[DialGroup] | None:
        return self._groups.get(namespace)

    def has_dial(self, key: str) -> bool:
        return key in self._dials

    def groups(self) -> list[type[DialGroup]]:
        return sorted(self._groups.values(), key=lambda g: (g._meta.order, str(g._meta.label).lower()))

    def dials(self) -> Iterator[Dial]:
        for group in self.groups():
            yield from group._meta.dials.values()

    def keys(self) -> list[str]:
        return list(self._dials)


registry = Registry()
