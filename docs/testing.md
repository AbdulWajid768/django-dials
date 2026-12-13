# Testing

`override_dials` pins values for a test. It validates what you pass when the override is entered, so a typo in a
key or a wrong type fails before the test body runs.

```python
from django_dials import override_dials


@override_dials(billing__trial_days=3)  # double underscore for the dot
def test_short_trial(): ...


@override_dials({'billing.currency': 'eur', 'site.maintenance': True})
class CheckoutTests(TestCase): ...


def test_inline():
    with override_dials(billing__trial_days=3):
        ...
```

Overrides take precedence over everything, including locks, and nest.

## pytest

```python
@pytest.fixture
def short_trial():
    with override_dials(billing__trial_days=1):
        yield
```

## Writing in tests

`dials.set` works in tests like anywhere else. Inside Django's `TestCase` or pytest-django's `db` fixture the test
runs in a transaction that is never committed, so the thread reads its own write back (read-your-own-writes) but
`on_commit` hooks, and so the `dial_changed` signal, never fire. Use `transaction=True` (or Django's
`captureOnCommitCallbacks`) to test receivers.

## Constance-style overrides

Projects moving from django-constance can keep `@override_config(TRIAL_DAYS=3)` from
`django_dials.compat.constance`; it resolves constance keys to dials.
