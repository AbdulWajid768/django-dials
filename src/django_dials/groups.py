"""Class-based dial groups: one class per admin page, namespaced keys, typed access."""

from __future__ import annotations

import copy
import re
from typing import Any, ClassVar

from django.utils.text import capfirst

from .exceptions import DialsConfigurationError
from .fields import Dial
from .registry import registry

_CAMEL_RE = re.compile(r'(?<!^)(?=[A-Z])')
_SUFFIXES = ('Dials', 'Settings', 'Config', 'Group')
# Form field names and DialGroup classmethods a dial may not shadow.
RESERVED_DIAL_NAMES = frozenset({'reason', 'clean', 'dial', 'as_dict', 'Meta'})


class GroupOptions:
    """Resolved ``class Meta`` options of a dial group."""

    def __init__(self, cls: type, meta: Any) -> None:
        name = cls.__name__
        for suffix in _SUFFIXES:
            if name.endswith(suffix) and name != suffix:
                name = name[: -len(suffix)]
                break
        default_namespace = _CAMEL_RE.sub('_', name).lower()
        self.namespace: str = getattr(meta, 'namespace', default_namespace)
        self.label = getattr(meta, 'label', None) or capfirst(self.namespace.replace('_', ' '))
        self.description: str = getattr(meta, 'description', '') or (cls.__doc__ or '').strip()
        self.order: int = getattr(meta, 'order', 100)
        self.icon: str = getattr(meta, 'icon', '')
        # Django permission strings ('app.codename'); None falls back to the model permissions of DialValue.
        self.view_permission: str | None = getattr(meta, 'view_permission', None)
        self.change_permission: str | None = getattr(meta, 'change_permission', None)
        # Require a reason with every change made from the admin.
        self.require_reason: bool = getattr(meta, 'require_reason', False)
        self.abstract: bool = getattr(meta, 'abstract', False)
        self.app_label: str = cls.__module__.split('.')[0]
        self.dials: dict[str, Dial] = {}
        self.sections: list[tuple[str, list[str]]] = list(getattr(meta, 'sections', []))

    def __repr__(self) -> str:
        return f'<GroupOptions {self.namespace}>'


class DialGroupMeta(type):
    def __new__(mcs, name: str, bases: tuple[type, ...], attrs: dict[str, Any], **kwargs: Any):
        meta = attrs.pop('Meta', None)
        cls = super().__new__(mcs, name, bases, attrs, **kwargs)
        if not any(isinstance(b, DialGroupMeta) for b in bases):
            return cls  # DialGroup itself

        options = GroupOptions(cls, meta)
        cls._meta = options
        inherited: dict[str, Dial] = {}
        for base in reversed(cls.__mro__[1:]):
            base_meta = base.__dict__.get('_meta')
            if base_meta is not None:
                inherited.update(base_meta.dials)
        own = dict(
            sorted(
                ((k, v) for k, v in attrs.items() if isinstance(v, Dial)),
                key=lambda kv: kv[1].creation_counter,
            )
        )
        for attr in list(inherited) + [k for k in own if k not in inherited]:
            if attr in RESERVED_DIAL_NAMES or attr.startswith('_'):
                raise DialsConfigurationError(f'{name}.{attr}: dial names cannot be {attr!r}.')
            if attr in own:
                bound = own[attr]  # an overriding declaration replaces the inherited dial
            else:
                bound = copy.deepcopy(inherited[attr])
                type.__setattr__(cls, attr, bound)
            bound.name = attr
            bound.group = None if options.abstract else cls
            options.dials[attr] = bound

        if not options.abstract:
            registry.register(cls)
        return cls

    def __setattr__(cls, name: str, value: Any) -> None:
        if isinstance(cls.__dict__.get(name), Dial):
            raise AttributeError(f'Use dials.set({cls._meta.namespace}.{name!r}, value) to change a dial.')
        super().__setattr__(name, value)


class DialGroup(metaclass=DialGroupMeta):
    """Declare runtime settings as class attributes; read them as ``MyGroup.attr`` (typed, cached).

    Optional ``class Meta``: namespace, label, description, order, icon, view_permission,
    change_permission, require_reason, sections ([('Title', ['dial', ...]), ...]), abstract.
    """

    _meta: ClassVar[GroupOptions]

    def __init__(self) -> None:
        raise TypeError('Dial groups are not instantiated; read values from the class.')

    @classmethod
    def clean(cls, values: dict[str, Any]) -> None:
        """Cross-dial validation. ``values`` maps dial name -> proposed value; raise ValidationError."""

    @classmethod
    def dial(cls, name: str) -> Dial:
        return cls._meta.dials[name]

    @classmethod
    def as_dict(cls) -> dict[str, Any]:
        from .store import store

        return {name: store.get(d.key) for name, d in cls._meta.dials.items()}
