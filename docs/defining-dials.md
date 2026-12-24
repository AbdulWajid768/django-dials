# Defining dials

## Groups

A group is a class that extends `DialGroup`. It gets one admin page and one namespace.

```python
import django_dials as d


class SiteDials(d.DialGroup):
    """Shown as the description on the admin page."""

    maintenance = d.BooleanDial(False, help_text='Serve the maintenance page to everyone but staff.')
    banner = d.TextDial('')

    class Meta:
        namespace = 'site'  # default: class name minus "Dials", snake_cased
        label = 'Site'  # default: namespace, capitalised
        description = '...'  # default: the docstring
        order = 10  # position in the admin sidebar; default 100
        icon = '🌐'  # shown on the dashboard card
        sections = [('Availability', ['maintenance']), ('Content', ['banner'])]
        require_reason = True  # the admin demands a reason for every change
        view_permission = 'site.view_site_dials'  # default: the django_dials model permissions
        change_permission = 'site.change_site_dials'
        abstract = False  # True: a base class that registers nothing
```

The namespaces `history` and `export` are reserved for admin URLs. Dial names cannot be `reason`, `clean`, `dial`,
`as_dict` or `Meta`, and cannot start with an underscore.

### Inheritance

An abstract group is a base for others. A subclass may add dials or redeclare an inherited one; the subclass's
declaration wins.

```python
class ProviderDials(d.DialGroup):
    enabled = d.BooleanDial(False)
    timeout = d.DurationDial(dt.timedelta(seconds=10))

    class Meta:
        abstract = True


class StripeDials(ProviderDials):
    enabled = d.BooleanDial(True)
    api_key = d.SecretDial()


class PaypalDials(ProviderDials):
    pass
```

### Cross-dial validation

`clean` receives every dial of the group, current values merged with the proposed change, and raises
`ValidationError` to refuse. It runs for admin saves, `dials.set`, resets, imports and the CLI.

```python
@classmethod
def clean(cls, values):
    if values['trial_days'] > values['max_trial_days']:
        raise ValidationError('The trial cannot be longer than the maximum trial.')
```

## Options every dial accepts

| Option | Meaning |
|---|---|
| `default` | The first positional argument. A value or a zero-argument callable. Required unless `nullable=True`. Mutable defaults are copied on every read. |
| `label` | Admin label; default is the name, capitalised. |
| `help_text` | Shown under the field. |
| `env_defaults` | `{'prod': 30, 'stage': 7}`: the default per environment name. See [Environments](environments.md). |
| `validators` | Django validators, run after type coercion. |
| `choices` | A list of values, or of `(value, label)` pairs. `ChoiceDial` and `MultipleChoiceDial` require it. |
| `nullable` | Allow `None`. The admin renders an empty field or a three-state checkbox. |
| `encrypted` | Store as a Fernet token. See [Encryption](encryption.md). Implies `secret`. |
| `secret` | Mask in the admin, history, CLI and export. A blank admin submission keeps the stored value. |
| `tags` | Searchable labels, for example `('billing', 'experimental')`. |
| `deprecated` | `True` or a message; the admin shows a warning badge. |

## Built-in types

| Dial | Python type | Extra options |
|---|---|---|
| `BooleanDial` | `bool` | |
| `IntegerDial` | `int` | `min_value`, `max_value` |
| `FloatDial` | `float` | `min_value`, `max_value`; NaN and infinity are rejected |
| `DecimalDial` | `Decimal` | `min_value`, `max_value`, `max_digits`, `decimal_places` |
| `StringDial` | `str` | `min_length`, `max_length`, `regex`, `strip=True` |
| `TextDial` | `str` | as `StringDial`, with a textarea; line endings normalised to `\n` |
| `EmailDial` | `str` | validated as an email address |
| `URLDial` | `str` | `schemes=['https']` |
| `ColorDial` | `str` | `#rrggbb`, with a colour picker |
| `SecretDial` | `str` | `encrypted=True, secret=True` by default; default is `''` |
| `ChoiceDial` | any | `choices` (required) |
| `MultipleChoiceDial` | `list` | `choices` (required) |
| `DateDial` | `date` | |
| `DateTimeDial` | aware `datetime` | naive input is interpreted in `TIME_ZONE` |
| `TimeDial` | `time` | |
| `DurationDial` | `timedelta` | text input as `1:30:00`, `1 02:00:00`, ISO 8601 `P1DT2H`, or seconds |
| `JSONDial` | any JSON value | `schema`: a JSON Schema dict (needs `jsonschema`) or a callable that raises `ValidationError` |
| `ListDial` | `list` | `item` (a dial for the elements; default `StringDial`), `min_items`, `max_items` |

Notes:

- `JSONDial.clean('"x"')` from Python keeps the string. Only text sources (the admin, CLI and env vars) are parsed
  as JSON.
- `ListDial` in the admin and CLI accepts one item per line, a comma-separated line, or a JSON array.
- Values larger than `DIALS_MAX_VALUE_BYTES` (64 KiB) are refused; the whole set of values is cached as one unit.

## Custom types

Subclass `Dial` (or a close built-in) and override what differs.

```python
import django_dials as d
from django import forms


class PercentDial(d.IntegerDial):
    """0 to 100, rendered with a range slider."""

    type_name = 'percent'
    widget = forms.NumberInput(attrs={'type': 'range', 'min': 0, 'max': 100})

    def __init__(self, default=0, **kwargs):
        super().__init__(default, min_value=0, max_value=100, **kwargs)
```

The hooks, in the order a value passes through them:

| Hook | Called when | Default |
|---|---|---|
| `to_python(value)` | coercing input from Python, the admin or a text source | identity |
| `validate(value)` | after coercion; raise `ValidationError` | runs `validators` and `choices` |
| `serialize(value)` | storing: Python value to JSON-compatible | identity |
| `deserialize(stored)` | loading: JSON to Python | identity |
| `parse_string(text)` | the CLI and environment variables | `to_python` |
| `formfield()` | building the admin field | `form_class(**form_kwargs())` |
| `to_form_initial(value)` / `form_equal(a, b)` | rendering the admin and deciding whether a submission changed anything | identity / `==`, with `True`, `1` and `1.0` told apart |
| `display(value)` | the admin's read-only rendering | `str`, masked when `secret` |

`clean(value)` runs `to_python` then `validate`; call it when you need both.
