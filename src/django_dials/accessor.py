"""``dials`` — dynamic access by namespace or key: ``dials.billing.trial_days`` / ``dials['billing.trial_days']``."""

from __future__ import annotations

from typing import Any

from .registry import registry
from .store import store


class _GroupProxy:
    __slots__ = ('_namespace',)

    def __init__(self, namespace: str) -> None:
        object.__setattr__(self, '_namespace', namespace)

    def __getattr__(self, name: str) -> Any:
        return store.get(f'{self._namespace}.{name}')

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(f'Use dials.set({self._namespace}.{name!r}, value) to change a dial.')

    def __dir__(self) -> list[str]:
        return list(registry.get_group(self._namespace)._meta.dials)

    def __repr__(self) -> str:
        return f'<dials.{self._namespace}>'


class Dials:
    def __getattr__(self, namespace: str) -> _GroupProxy:
        if namespace.startswith('_'):
            raise AttributeError(namespace)
        registry.get_group(namespace)
        return _GroupProxy(namespace)

    def __getitem__(self, key: str) -> Any:
        return store.get(key)

    def __contains__(self, key: str) -> bool:
        return registry.has_dial(key)

    def __dir__(self) -> list[str]:
        return [g._meta.namespace for g in registry.groups()]

    def get(self, key: str) -> Any:
        return store.get(key)

    def set(self, key: str, value: Any, **kwargs: Any) -> None:
        store.set(key, value, **kwargs)

    def set_many(self, values: dict[str, Any], **kwargs: Any) -> list[str]:
        return store.set_many(values, **kwargs)

    def reset(self, key: str, **kwargs: Any) -> bool:
        return store.reset(key, **kwargs)

    def describe(self, key: str):
        return store.describe(key)

    def all(self) -> dict[str, Any]:
        return {key: store.get(key) for key in registry.keys()}  # noqa: SIM118 - Registry is not a mapping

    def refresh(self) -> None:
        """Drop this process's snapshot so the next read reloads."""
        store.clear_local()


dials = Dials()
