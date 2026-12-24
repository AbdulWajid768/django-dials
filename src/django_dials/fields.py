"""Dial types: each owns coercion, validation, (de)serialization and its admin form field."""

from __future__ import annotations

import copy
import datetime as dt
import decimal
import json
import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Generic, TypeVar, overload

from django import forms
from django.core import validators as dj_validators
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime, parse_duration, parse_time
from django.utils.duration import duration_iso_string
from django.utils.encoding import force_str
from django.utils.text import capfirst

if TYPE_CHECKING:
    from .groups import DialGroup

T = TypeVar('T')


class _NotProvided:
    def __repr__(self) -> str:
        return 'NOT_PROVIDED'


NOT_PROVIDED: Any = _NotProvided()
TRUE_STRINGS = frozenset({'1', 'true', 't', 'yes', 'y', 'on'})
FALSE_STRINGS = frozenset({'0', 'false', 'f', 'no', 'n', 'off', ''})
SECRET_MASK = '••••••••'


class Dial(Generic[T]):
    """A single runtime setting. Subclass and override the hooks to add a type."""

    type_name = 'value'
    form_class: type[forms.Field] = forms.CharField
    widget: type[forms.Widget] | forms.Widget | None = None
    _creation_counter = 0

    def __init__(
        self,
        default: T | Callable[[], T] = NOT_PROVIDED,
        *,
        label: str | None = None,
        help_text: str = '',
        env_defaults: Mapping[str, T | Callable[[], T]] | None = None,
        validators: Iterable[Callable[[Any], None]] = (),
        choices: Sequence[tuple[Any, str]] | Sequence[Any] | None = None,
        nullable: bool = False,
        encrypted: bool = False,
        secret: bool = False,
        tags: Iterable[str] = (),
        deprecated: str | bool = False,
    ) -> None:
        if default is NOT_PROVIDED and not nullable:
            raise TypeError(f'{type(self).__name__} needs a default (or nullable=True).')
        self.default = None if default is NOT_PROVIDED else default
        self.label = label
        self.help_text = help_text
        self.env_defaults = {str(k).strip().lower(): v for k, v in (env_defaults or {}).items()}
        self.validators = list(validators)
        self.choices = _normalise_choices(choices)
        self.nullable = nullable
        self.secret = secret or encrypted
        self.encrypted = encrypted
        self.tags = tuple(tags)
        self.deprecated = deprecated
        self.name: str = ''
        self.group: type[DialGroup] | None = None
        Dial._creation_counter += 1
        self.creation_counter = Dial._creation_counter

    # -- binding ---------------------------------------------------------------------------------------------------

    def __set_name__(self, owner: type, name: str) -> None:
        self.name = name

    @property
    def key(self) -> str:
        if self.group is None:
            return self.name
        return f'{self.group._meta.namespace}.{self.name}'

    @property
    def verbose_name(self) -> str:
        return self.label or capfirst(self.name.replace('_', ' '))

    @overload
    def __get__(self, instance: None, owner: type) -> T: ...

    @overload
    def __get__(self, instance: object, owner: type) -> T: ...

    def __get__(self, instance: object | None, owner: type) -> T:
        if self.group is None:  # still inside the class body / abstract group
            return self  # type: ignore[return-value]
        from .store import store

        return store.get(self.key)

    def __set__(self, instance: object, value: Any) -> None:
        raise AttributeError(f'Use dials.set({self.key!r}, value) to change a dial.')

    def __repr__(self) -> str:
        return f'<{type(self).__name__} {self.key or "(unbound)"}>'

    # -- defaults --------------------------------------------------------------------------------------------------

    def get_default(self, environment: str | None = None) -> T:
        if environment is None:
            from .conf import dials_settings

            environment = dials_settings.ENVIRONMENT
        value = self.env_defaults.get(environment, self.default) if environment else self.default
        return value() if callable(value) else copy_value(value)

    def form_equal(self, a: T, b: T) -> bool:
        """Whether a submitted form value means the same as the stored one (so an untouched form writes nothing)."""
        return same_value(a, b)

    # -- conversion hooks ------------------------------------------------------------------------------------------

    def to_python(self, value: Any) -> T:
        """Coerce form/CLI/JSON input to the Python type; raise ValidationError on bad input."""
        return value

    def parse_string(self, raw: str) -> T:
        """Parse a value given as text (env vars, CLI)."""
        return self.to_python(raw)

    def serialize(self, value: T) -> Any:
        """Python value -> JSON-compatible value for storage."""
        return value

    def deserialize(self, stored: Any) -> T:
        """Stored JSON value -> Python value."""
        return self.to_python(stored)

    def validate(self, value: T) -> None:
        if value is None:
            if not self.nullable:
                raise ValidationError('This dial cannot be empty.', code='required')
            return
        if self.choices is not None:
            allowed = {c for c, _ in self.choices}
            values = value if isinstance(value, list | tuple | set) else [value]
            bad = [v for v in values if v not in allowed]
            if bad:
                raise ValidationError(f'{bad[0]!r} is not one of the available choices.', code='invalid_choice')
        errors = []
        for validator in self.validators:
            try:
                validator(value)
            except ValidationError as exc:
                errors.extend(exc.error_list)
        if errors:
            raise ValidationError(errors)

    def clean(self, value: Any) -> T:
        value = None if value is None else self.to_python(value)
        self.validate(value)
        return value

    def display(self, value: T) -> str:
        if self.secret:
            return SECRET_MASK if value not in (None, '') else ''
        if value is None:
            return '—'
        if self.choices is not None and not isinstance(value, list):
            return force_str(dict(self.choices).get(value, value))
        return force_str(value)

    # -- forms -----------------------------------------------------------------------------------------------------

    def form_kwargs(self) -> dict[str, Any]:
        return {}

    def formfield(self, **overrides: Any) -> forms.Field:
        kwargs: dict[str, Any] = {
            'label': self.verbose_name,
            'help_text': self.help_text,
            'required': not self.nullable,
        }
        if self.widget is not None:
            kwargs['widget'] = self.widget
        if self.choices is not None:
            field = forms.TypedChoiceField(
                choices=([('', '---------')] if self.nullable else []) + list(self.choices),
                coerce=self.to_python,
                empty_value=None,
                **kwargs,
            )
        else:
            kwargs.update(self.form_kwargs())
            kwargs.update(overrides)
            field = self.form_class(**kwargs)
        field.dial = self  # type: ignore[attr-defined]
        return field

    def to_form_initial(self, value: T) -> Any:
        return value

    def describe(self) -> dict[str, Any]:
        return {
            'key': self.key,
            'type': self.type_name,
            'label': self.verbose_name,
            'help_text': force_str(self.help_text),
            'nullable': self.nullable,
            'secret': self.secret,
            'encrypted': self.encrypted,
            'tags': list(self.tags),
            'choices': [[c, force_str(label)] for c, label in self.choices] if self.choices else None,
        }


def copy_value(value: Any) -> Any:
    """Containers are copied so a caller mutating a value cannot change the default or the cached snapshot."""
    return copy.deepcopy(value) if isinstance(value, list | dict | set) else value


def same_value(a: Any, b: Any) -> bool:
    """``==``, except that ``True``, ``1`` and ``1.0`` differ, at any depth, as they do in JSON."""
    if isinstance(a, bool | int | float) and isinstance(b, bool | int | float):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(v, b[k]) for k, v in a.items())
    if isinstance(a, list | tuple) and isinstance(b, list | tuple):
        return len(a) == len(b) and all(map(same_value, a, b))
    return a == b


def _normalise_choices(choices: Any) -> list[tuple[Any, str]] | None:
    if choices is None:
        return None
    if callable(choices):
        choices = choices()
    out = []
    for choice in choices:
        if isinstance(choice, list | tuple) and len(choice) == 2:
            out.append((choice[0], choice[1]))
        else:
            out.append((choice, force_str(choice)))
    return out


class BooleanDial(Dial[bool]):
    type_name = 'boolean'
    form_class = forms.BooleanField

    def formfield(self, **overrides: Any) -> forms.Field:
        if self.nullable:
            self.form_class = forms.NullBooleanField
        field = super().formfield(**overrides)
        field.required = False
        return field

    def to_python(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return bool(value)
        text = str(value).strip().lower()
        if text in TRUE_STRINGS:
            return True
        if text in FALSE_STRINGS:
            return False
        raise ValidationError(f'{value!r} is not a boolean.', code='invalid')

    def validate(self, value: bool) -> None:
        if value is None and not self.nullable:
            raise ValidationError('This dial cannot be empty.', code='required')

    def display(self, value: bool) -> str:
        return {True: 'Yes', False: 'No'}.get(value, '—')


class _NumberDial(Dial[T]):
    def __init__(self, default: Any = NOT_PROVIDED, *, min_value: Any = None, max_value: Any = None, **kwargs: Any):
        self.min_value, self.max_value = min_value, max_value
        validators = list(kwargs.pop('validators', ()))
        if min_value is not None:
            validators.append(dj_validators.MinValueValidator(min_value))
        if max_value is not None:
            validators.append(dj_validators.MaxValueValidator(max_value))
        super().__init__(default, validators=validators, **kwargs)

    def form_kwargs(self) -> dict[str, Any]:
        return {'min_value': self.min_value, 'max_value': self.max_value}


class IntegerDial(_NumberDial[int]):
    type_name = 'integer'
    form_class = forms.IntegerField

    def to_python(self, value: Any) -> int:
        if isinstance(value, bool):
            raise ValidationError('Expected an integer, got a boolean.', code='invalid')
        try:
            if isinstance(value, float) and not value.is_integer():
                raise ValueError
            return int(value)
        except (TypeError, ValueError):
            raise ValidationError(f'{value!r} is not an integer.', code='invalid') from None


class FloatDial(_NumberDial[float]):
    type_name = 'float'
    form_class = forms.FloatField

    def to_python(self, value: Any) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValidationError(f'{value!r} is not a number.', code='invalid') from None
        if not math.isfinite(number):
            raise ValidationError('NaN and infinity are not allowed.', code='invalid')
        return number


class DecimalDial(_NumberDial[decimal.Decimal]):
    type_name = 'decimal'
    form_class = forms.DecimalField

    def __init__(
        self,
        default: Any = NOT_PROVIDED,
        *,
        max_digits: int | None = None,
        decimal_places: int | None = None,
        **kwargs: Any,
    ):
        self.max_digits, self.decimal_places = max_digits, decimal_places
        super().__init__(default, **kwargs)
        if max_digits is not None or decimal_places is not None:
            self.validators.append(dj_validators.DecimalValidator(max_digits, decimal_places))

    def form_kwargs(self) -> dict[str, Any]:
        return {**super().form_kwargs(), 'max_digits': self.max_digits, 'decimal_places': self.decimal_places}

    def to_python(self, value: Any) -> decimal.Decimal:
        if isinstance(value, float):
            value = repr(value)
        try:
            number = decimal.Decimal(str(value).strip())
        except (decimal.InvalidOperation, TypeError, ValueError):
            raise ValidationError(f'{value!r} is not a decimal.', code='invalid') from None
        if not number.is_finite():
            raise ValidationError('NaN and infinity are not allowed.', code='invalid')
        return number

    def serialize(self, value: decimal.Decimal) -> str:
        return str(value)


class StringDial(Dial[str]):
    type_name = 'string'
    form_class = forms.CharField

    def __init__(
        self,
        default: Any = NOT_PROVIDED,
        *,
        min_length: int | None = None,
        max_length: int | None = None,
        regex: str | None = None,
        strip: bool = True,
        **kwargs: Any,
    ):
        self.min_length, self.max_length, self.strip = min_length, max_length, strip
        validators = list(kwargs.pop('validators', ()))
        if min_length is not None:
            validators.append(dj_validators.MinLengthValidator(min_length))
        if max_length is not None:
            validators.append(dj_validators.MaxLengthValidator(max_length))
        if regex is not None:
            validators.append(dj_validators.RegexValidator(re.compile(regex)))
        super().__init__(default, validators=validators, **kwargs)

    def form_kwargs(self) -> dict[str, Any]:
        kwargs = {'min_length': self.min_length, 'max_length': self.max_length}
        if self.form_class is forms.CharField:  # EmailField/URLField pass strip themselves
            kwargs['strip'] = self.strip
        return kwargs

    def formfield(self, **overrides: Any) -> forms.Field:
        field = super().formfield(**overrides)
        if isinstance(field, forms.CharField):
            field.required = False  # an empty string is a valid value
            field.empty_value = None if self.nullable else ''
        return field

    def to_python(self, value: Any) -> str:
        text = force_str(value).replace('\r\n', '\n')
        return text.strip() if self.strip else text

    def validate(self, value: str) -> None:
        if value == '' and not self.nullable:
            value_ok = self.min_length in (None, 0)
            if not value_ok:
                raise ValidationError('This dial cannot be empty.', code='required')
        super().validate(value)


class TextDial(StringDial):
    type_name = 'text'
    widget = forms.Textarea(attrs={'rows': 4})


class EmailDial(StringDial):
    type_name = 'email'
    form_class = forms.EmailField

    def __init__(self, default: Any = NOT_PROVIDED, **kwargs: Any):
        super().__init__(default, **kwargs)
        self.validators.append(_skip_empty(dj_validators.validate_email))


class URLDial(StringDial):
    type_name = 'url'
    form_class = forms.URLField

    def __init__(self, default: Any = NOT_PROVIDED, *, schemes: Sequence[str] | None = None, **kwargs: Any):
        super().__init__(default, **kwargs)
        self.validators.append(_skip_empty(dj_validators.URLValidator(schemes=schemes)))

    def form_kwargs(self) -> dict[str, Any]:
        return {**super().form_kwargs(), 'assume_scheme': 'https'} if _url_field_has_assume_scheme() else {}


class ColorDial(StringDial):
    type_name = 'color'
    widget = forms.TextInput(attrs={'type': 'color'})

    def __init__(self, default: Any = NOT_PROVIDED, **kwargs: Any):
        super().__init__(default, regex=r'^#[0-9a-fA-F]{6}$', **kwargs)


class SecretDial(StringDial):
    """A masked string, encrypted at rest by default. A blank admin submission keeps the stored secret."""

    type_name = 'secret'
    widget = forms.PasswordInput(render_value=False, attrs={'autocomplete': 'new-password'})

    def __init__(self, default: Any = '', *, encrypted: bool = True, **kwargs: Any):
        super().__init__(default, encrypted=encrypted, secret=True, **kwargs)


class ChoiceDial(Dial[T]):
    type_name = 'choice'

    def __init__(self, default: Any = NOT_PROVIDED, *, choices: Any, **kwargs: Any):
        super().__init__(default, choices=choices, **kwargs)

    def to_python(self, value: Any) -> T:
        for choice, _ in self.choices or ():
            if value == choice or force_str(value) == force_str(choice):
                return choice
        return value


class MultipleChoiceDial(Dial[list]):
    type_name = 'multiple_choice'

    def __init__(self, default: Any = NOT_PROVIDED, *, choices: Any, **kwargs: Any):
        super().__init__(default, choices=choices, **kwargs)

    def formfield(self, **overrides: Any) -> forms.Field:
        field = forms.TypedMultipleChoiceField(
            choices=self.choices,
            coerce=self._coerce_one,
            required=False,
            label=self.verbose_name,
            help_text=self.help_text,
            widget=forms.CheckboxSelectMultiple,
        )
        field.dial = self  # type: ignore[attr-defined]
        return field

    def to_form_initial(self, value: list) -> Any:
        return list(value or [])

    def form_equal(self, a: list, b: list) -> bool:
        return (a or []) == (b or []) if self.nullable else a == b

    def _coerce_one(self, value: Any) -> Any:
        for choice, _ in self.choices or ():
            if value == choice or force_str(value) == force_str(choice):
                return choice
        return value

    def to_python(self, value: Any) -> list:
        if isinstance(value, str):
            value = _parse_list_text(value, split_on=',')
        if not isinstance(value, list | tuple | set):
            raise ValidationError(f'{value!r} is not a list.', code='invalid')
        return [self._coerce_one(v) for v in value]

    def display(self, value: list) -> str:
        labels = dict(self.choices or ())
        return ', '.join(force_str(labels.get(v, v)) for v in value or []) or '—'


class DateDial(Dial[dt.date]):
    type_name = 'date'
    form_class = forms.DateField
    widget = forms.DateInput(attrs={'type': 'date'})

    def to_python(self, value: Any) -> dt.date:
        if isinstance(value, dt.datetime):
            return value.date()
        if isinstance(value, dt.date):
            return value
        parsed = parse_date(force_str(value).strip())
        if parsed is None:
            raise ValidationError(f'{value!r} is not a date (YYYY-MM-DD).', code='invalid')
        return parsed

    def serialize(self, value: dt.date) -> str:
        return value.isoformat()

    def to_form_initial(self, value: dt.date) -> Any:
        return value.isoformat() if value else value


class DateTimeDial(Dial[dt.datetime]):
    type_name = 'datetime'
    form_class = forms.DateTimeField
    widget = forms.DateTimeInput(attrs={'type': 'datetime-local', 'step': 'any'})

    def to_python(self, value: Any) -> dt.datetime:
        if not isinstance(value, dt.datetime):
            parsed = parse_datetime(force_str(value).strip())
            if parsed is None:
                raise ValidationError(f'{value!r} is not an ISO-8601 datetime.', code='invalid')
            value = parsed
        if timezone.is_naive(value) and _use_tz():
            value = timezone.make_aware(value, timezone.get_default_timezone())
        return value

    def serialize(self, value: dt.datetime) -> str:
        return value.isoformat()

    def to_form_initial(self, value: dt.datetime) -> Any:
        if not value:
            return value
        local = timezone.localtime(value) if timezone.is_aware(value) else value
        return local.isoformat(timespec='milliseconds' if local.microsecond else 'seconds')

    def form_equal(self, a: dt.datetime, b: dt.datetime) -> bool:
        if a is None or b is None:
            return a is b
        return a.replace(microsecond=a.microsecond // 1000 * 1000) == b.replace(
            microsecond=b.microsecond // 1000 * 1000
        )


class TimeDial(Dial[dt.time]):
    type_name = 'time'
    form_class = forms.TimeField
    widget = forms.TimeInput(attrs={'type': 'time', 'step': '1'})

    def to_python(self, value: Any) -> dt.time:
        if isinstance(value, dt.time):
            return value
        parsed = parse_time(force_str(value).strip())
        if parsed is None:
            raise ValidationError(f'{value!r} is not a time (HH:MM[:SS]).', code='invalid')
        return parsed

    def serialize(self, value: dt.time) -> str:
        return value.isoformat()


class DurationDial(Dial[dt.timedelta]):
    type_name = 'duration'
    form_class = forms.DurationField

    def to_python(self, value: Any) -> dt.timedelta:
        if isinstance(value, dt.timedelta):
            return value
        if isinstance(value, int | float) and not isinstance(value, bool):
            return dt.timedelta(seconds=value)
        parsed = parse_duration(force_str(value).strip())
        if parsed is None:
            raise ValidationError(f'{value!r} is not a duration (e.g. "1 02:00:00", "P1DT2H" or seconds).')
        return parsed

    def serialize(self, value: dt.timedelta) -> str:
        return duration_iso_string(value)


class _JSONFormField(forms.JSONField):
    empty_values = [None, '']  # {} and [] are real values, not "empty"


class JSONDial(Dial[Any]):
    """Arbitrary JSON. ``schema`` may be a callable validator or a JSON Schema dict (needs ``jsonschema``).

    A ``str`` passed to ``dials.set`` is stored as a JSON string; text sources (CLI, env vars) are parsed.
    """

    type_name = 'json'
    form_class = _JSONFormField
    widget = forms.Textarea(attrs={'rows': 8, 'class': 'dials-code'})

    def __init__(
        self,
        default: Any = NOT_PROVIDED,
        *,
        schema: Mapping[str, Any] | Callable[[Any], None] | None = None,
        **kwargs: Any,
    ):
        super().__init__(default, **kwargs)
        self.schema = schema
        if schema is not None:
            self.validators.append(_schema_validator(schema))

    def parse_string(self, raw: str) -> Any:
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValidationError(f'Invalid JSON: {exc}', code='invalid') from None

    def validate(self, value: Any) -> None:
        super().validate(value)
        from .encryption import is_encrypted

        if is_encrypted(value):
            raise ValidationError('This value has the shape of an encrypted token and cannot be stored.')

    def display(self, value: Any) -> str:
        return '—' if value is None else json.dumps(value, ensure_ascii=False)


class ListDial(Dial[list]):
    """A list of items of one dial type, edited one per line."""

    type_name = 'list'
    form_class = forms.CharField
    widget = forms.Textarea(attrs={'rows': 4})

    def __init__(
        self,
        default: Any = NOT_PROVIDED,
        *,
        item: Dial | None = None,
        min_items: int | None = None,
        max_items: int | None = None,
        **kwargs: Any,
    ):
        super().__init__(default, **kwargs)
        self.item = item or StringDial('')
        self.min_items, self.max_items = min_items, max_items

    def formfield(self, **overrides: Any) -> forms.Field:
        field = super().formfield(**overrides)
        field.required = False
        return field

    def to_python(self, value: Any) -> list:
        items = _parse_list_text(value, split_on='\n') if isinstance(value, str) else value
        if not isinstance(items, list | tuple | set):
            raise ValidationError(f'{value!r} is not a list.', code='invalid')
        return [self.item.clean(i) for i in items]

    def validate(self, value: list) -> None:
        super().validate(value)
        if value is None:
            return
        if self.min_items is not None and len(value) < self.min_items:
            raise ValidationError(f'Needs at least {self.min_items} item(s).', code='min_items')
        if self.max_items is not None and len(value) > self.max_items:
            raise ValidationError(f'Allows at most {self.max_items} item(s).', code='max_items')

    def serialize(self, value: list) -> list:
        return [self.item.serialize(v) for v in value]

    def deserialize(self, stored: Any) -> list:
        if not isinstance(stored, list):
            raise ValidationError(f'Stored value {stored!r} is not a list.', code='invalid')
        return [self.item.deserialize(v) for v in stored]

    def to_form_initial(self, value: list) -> str:
        return '\n'.join(force_str(self.item.serialize(v)) for v in value or [])

    def display(self, value: list) -> str:
        return ', '.join(self.item.display(v) for v in value or []) or '—'


def _parse_list_text(text: str, *, split_on: str) -> Any:
    """A JSON array when the text looks like one, else one item per ``split_on``; blank items are dropped."""
    text = text.strip()
    if text.startswith('['):
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValidationError(f'Invalid JSON list: {exc}', code='invalid') from None
    return [item.strip() for item in text.split(split_on) if item.strip()]


def _skip_empty(validator: Callable[[Any], None]) -> Callable[[Any], None]:
    def wrapped(value: Any) -> None:
        if value not in (None, ''):
            validator(value)

    return wrapped


def _schema_validator(schema: Any) -> Callable[[Any], None]:
    if callable(schema):
        return schema

    def validate(value: Any) -> None:
        try:
            import jsonschema
        except ImportError as exc:
            raise ValidationError('JSON Schema validation needs `pip install jsonschema`.') from exc
        try:
            jsonschema.validate(value, schema)
        except jsonschema.ValidationError as exc:
            raise ValidationError(f'Schema violation: {exc.message}', code='schema') from None

    return validate


def _use_tz() -> bool:
    from django.conf import settings

    return getattr(settings, 'USE_TZ', True)


def _url_field_has_assume_scheme() -> bool:
    import inspect

    return 'assume_scheme' in inspect.signature(forms.URLField.__init__).parameters
