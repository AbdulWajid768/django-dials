"""django-dials: typed, cached, audited runtime settings for Django."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

__version__ = '0.1.0.dev0'

__all__ = [
    'BooleanDial',
    'ChoiceDial',
    'ColorDial',
    'DateDial',
    'DateTimeDial',
    'DecimalDial',
    'Dial',
    'DialGroup',
    'DurationDial',
    'EmailDial',
    'FloatDial',
    'IntegerDial',
    'JSONDial',
    'ListDial',
    'MultipleChoiceDial',
    'SecretDial',
    'StringDial',
    'TextDial',
    'TimeDial',
    'URLDial',
    'dials',
    'override_dials',
    'DialState',
    'dial_changed',
    'DialsError',
    'DialsConfigurationError',
    'DialsDecryptionError',
    'DialLockedError',
    'UnknownDialError',
]

if TYPE_CHECKING:
    from .accessor import dials
    from .fields import (
        BooleanDial,
        ChoiceDial,
        ColorDial,
        DateDial,
        DateTimeDial,
        DecimalDial,
        Dial,
        DurationDial,
        EmailDial,
        FloatDial,
        IntegerDial,
        JSONDial,
        ListDial,
        MultipleChoiceDial,
        SecretDial,
        StringDial,
        TextDial,
        TimeDial,
        URLDial,
    )
    from .groups import DialGroup
    from .testing import override_dials

_LAZY = {name: 'fields' for name in __all__} | {
    'DialGroup': 'groups',
    'dials': 'accessor',
    'override_dials': 'testing',
    'DialState': 'store',
    'dial_changed': 'signals',
    'DialsError': 'exceptions',
    'DialsConfigurationError': 'exceptions',
    'DialsDecryptionError': 'exceptions',
    'DialLockedError': 'exceptions',
    'UnknownDialError': 'exceptions',
}


def __getattr__(name: str) -> Any:
    # Lazy so `import django_dials` in settings.py does not import Django models before apps are ready.
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(name)
    from importlib import import_module

    return getattr(import_module(f'.{module}', __name__), name)
