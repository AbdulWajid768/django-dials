"""Move from django-constance in three steps: generate ``dials.py`` from ``CONSTANCE_CONFIG``, import the stored
values, then switch ``from constance import config`` to ``from django_dials.compat.constance import config``."""

from __future__ import annotations

import datetime as dt
import keyword
import re
from decimal import Decimal
from typing import Any

from ..exceptions import UnknownDialError
from ..groups import RESERVED_DIAL_NAMES
from ..registry import RESERVED_NAMESPACES, registry
from ..store import store
from ..testing import override_dials

# constance type -> (dial class, extra kwargs)
TYPE_MAP: dict[type, str] = {
    bool: 'BooleanDial',
    int: 'IntegerDial',
    float: 'FloatDial',
    Decimal: 'DecimalDial',
    str: 'StringDial',
    dt.datetime: 'DateTimeDial',
    dt.date: 'DateDial',
    dt.time: 'TimeDial',
    dt.timedelta: 'DurationDial',
    list: 'ListDial',
    dict: 'JSONDial',
}
# Hints taken from the form-field path of a CONSTANCE_ADDITIONAL_FIELDS entry.
FIELD_PATH_HINTS = (
    ('Email', 'EmailDial'),
    ('URL', 'URLDial'),
    ('JSON', 'JSONDial'),
    ('Boolean', 'BooleanDial'),
    ('Integer', 'IntegerDial'),
    ('Decimal', 'DecimalDial'),
    ('Float', 'FloatDial'),
    ('DateTime', 'DateTimeDial'),
    ('Date', 'DateDial'),
    ('Time', 'TimeDial'),
    ('Duration', 'DurationDial'),
)
SECRET_HINT = re.compile(r'(secret|password|token|api_key|apikey|private_key)', re.IGNORECASE)
_SLUG_RE = re.compile(r'[^a-z0-9]+')


def dial_name(constance_key: str) -> str:
    """``TRIAL_DAYS`` -> ``trial_days``; names a dial may not use get a ``_value`` suffix."""
    name = _SLUG_RE.sub('_', constance_key.lower()).strip('_') or 'value'
    if name[0].isdigit():
        name = f'v_{name}'
    if name in RESERVED_DIAL_NAMES or keyword.iskeyword(name) or name.startswith('_'):
        name = f'{name}_value'
    return name


def namespace_for(title: str) -> str:
    slug = _SLUG_RE.sub('_', str(title).lower()).strip('_')
    if not slug or slug[0].isdigit() or slug in RESERVED_NAMESPACES:
        slug = f'group_{slug}'
    return slug


def class_name_for(namespace: str) -> str:
    return ''.join(part.capitalize() for part in namespace.split('_')) + 'Dials'


def _dial_class(default: Any, type_hint: Any, additional_fields: dict[str, Any], name: str) -> tuple[str, dict, str]:
    """Pick (dial class, kwargs, comment) for one CONSTANCE_CONFIG entry."""
    kwargs: dict[str, Any] = {}
    if isinstance(type_hint, str):
        spec = additional_fields.get(type_hint)
        if spec is None:
            return 'StringDial', kwargs, f'TODO: constance type {type_hint!r} is not in CONSTANCE_ADDITIONAL_FIELDS'
        path, field_kwargs = (
            (spec[0], spec[1] if len(spec) > 1 else {}) if isinstance(spec, list | tuple) else (spec, {})
        )
        if 'choices' in field_kwargs:
            kwargs['choices'] = list(field_kwargs['choices'])
            return 'ChoiceDial', kwargs, ''
        widget = str(field_kwargs.get('widget', ''))
        if 'Textarea' in widget:
            return 'TextDial', kwargs, ''
        if 'PasswordInput' in widget:
            return 'SecretDial', kwargs, ''
        for hint, cls in FIELD_PATH_HINTS:
            if hint in str(path):
                return cls, kwargs, ''
        return 'StringDial', kwargs, f'TODO: review, was constance field {path}'
    python_type = type_hint if isinstance(type_hint, type) else type(default)
    if python_type is bool or (python_type is int and isinstance(default, bool)):
        return 'BooleanDial', kwargs, ''
    cls = TYPE_MAP.get(python_type)
    if cls is None:
        return 'JSONDial', kwargs, f'TODO: review, constance type {python_type.__name__} has no direct equivalent'
    if cls == 'StringDial':
        if SECRET_HINT.search(name):
            note = 'was a plain string in constance; now encrypted at rest'
            if default:
                note = f'TODO: {note}; the default {default!r} was dropped, secrets have no default'
            return 'SecretDial', kwargs, note
        if isinstance(default, str) and ('\n' in default or len(default) > 120):
            return 'TextDial', kwargs, ''
    return cls, kwargs, ''


def _literal(value: Any) -> str:
    if isinstance(value, Decimal):
        return f"Decimal('{value}')"
    if isinstance(value, dt.datetime | dt.date | dt.time | dt.timedelta):
        return repr(value).replace('datetime.', 'dt.')
    return repr(value)


def generate_dials_module(
    config: dict[str, tuple],
    fieldsets: Any = None,
    additional_fields: dict[str, Any] | None = None,
) -> str:
    """Source of a ``dials.py`` equivalent to a ``CONSTANCE_CONFIG`` (grouped by ``CONSTANCE_CONFIG_FIELDSETS``)."""
    additional_fields = additional_fields or {}
    groups: list[tuple[str, list[str]]] = []
    if fieldsets:
        items = fieldsets.items() if isinstance(fieldsets, dict) else fieldsets
        for title, spec in items:
            fields = spec['fields'] if isinstance(spec, dict) else spec
            groups.append((str(title), list(fields)))
        placed = {k for _, keys in groups for k in keys}
        rest = [k for k in config if k not in placed]
        if rest:
            groups.append(('Other', rest))
    else:
        groups.append(('Constance', list(config)))

    uses_decimal = uses_datetime = False
    lines = ['class_placeholder']
    body: list[str] = []
    seen_namespaces: set[str] = set()
    for title, keys in groups:
        namespace = namespace_for(title)
        while namespace in seen_namespaces:
            namespace += '_'
        seen_namespaces.add(namespace)
        body += ['', '', f'class {class_name_for(namespace)}(d.DialGroup):', f'    """{title}."""', '']
        for key in keys:
            if key not in config:
                body.append(f'    # TODO: the fieldset lists {key!r}, which is not in CONSTANCE_CONFIG')
                continue
            entry = config[key]
            default, help_text = entry[0], entry[1] if len(entry) > 1 else ''
            type_hint = entry[2] if len(entry) > 2 else None
            name = dial_name(key)
            cls, kwargs, comment = _dial_class(default, type_hint, additional_fields, key)
            uses_decimal |= isinstance(default, Decimal)
            uses_datetime |= isinstance(default, dt.date | dt.time | dt.timedelta)
            args = [] if cls == 'SecretDial' else [_literal(default)]
            if cls == 'ListDial' and not isinstance(default, list):
                args = [_literal(list(default) if default else [])]
            for k, v in kwargs.items():
                args.append(f'{k}={v!r}')
            if help_text:
                args.append(f'help_text={str(help_text)!r}')
            line = f'    {name} = d.{cls}({", ".join(args)})'
            if comment:
                line += f'  # {comment}'
            body.append(line)
            if name != key.lower():
                body.append(f'    # constance key: {key} (import with --map {key}={namespace}.{name})')
        body += ['', '    class Meta:', f"        namespace = '{namespace}'", f'        label = {title!r}']
    header = [
        '"""Generated from CONSTANCE_CONFIG by `manage.py dials from-constance`. Review the TODOs, then delete',
        'CONSTANCE_CONFIG and import the stored values with `manage.py dials import-constance`."""',
        '',
    ]
    if uses_datetime:
        header.append('import datetime as dt')
    if uses_decimal:
        header.append('from decimal import Decimal')
    header += ['', 'import django_dials as d']
    lines = header + body
    return '\n'.join(lines).rstrip() + '\n'


class _ConstanceConfig:
    """Drop-in for ``constance.config``: ``config.TRIAL_DAYS`` reads the dial named ``trial_days`` in any group."""

    def __getattr__(self, key: str) -> Any:
        if key.startswith('_'):
            raise AttributeError(key)
        return store.get(resolve_key(key))

    def __setattr__(self, key: str, value: Any) -> None:
        store.set(resolve_key(key), value, source='compat')

    def __dir__(self) -> list[str]:
        return sorted({d.name.upper() for d in registry.dials()})


_name_index: dict[str, dict[str, list[str]]] = {}


def keys_by_name() -> dict[str, list[str]]:
    """Dial name -> every key with that name, rebuilt only when the set of registered groups changes."""
    stamp = ','.join(g._meta.namespace for g in registry.groups())
    if stamp not in _name_index:
        index: dict[str, list[str]] = {}
        for dial in registry.dials():
            index.setdefault(dial.name, []).append(dial.key)
        _name_index.clear()
        _name_index[stamp] = index
    return _name_index[stamp]


def resolve_key(constance_key: str) -> str:
    """Map a constance-style ``KEY`` to the one dial whose name matches it (case-insensitively)."""
    index = keys_by_name()
    matches = index.get(constance_key.lower()) or index.get(dial_name(constance_key)) or []
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise UnknownDialError(f'No dial is named {constance_key.lower()!r} (for constance key {constance_key}).')
    raise UnknownDialError(f'Constance key {constance_key} is ambiguous: {matches}. Read it by its full dial key.')


config = _ConstanceConfig()


def context_processor(request: Any) -> dict[str, Any]:
    """Replacement for ``constance.context_processors.config``: ``{{ config.TRIAL_DAYS }}`` keeps working."""
    return {'config': config}


class override_config(override_dials):  # noqa: N801 - mirrors constance's helper
    """``@override_config(TRIAL_DAYS=3)``: constance keys resolved to dials."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__({resolve_key(k): v for k, v in kwargs.items()})
