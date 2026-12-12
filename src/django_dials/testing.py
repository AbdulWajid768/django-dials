"""Test helpers: ``override_dials`` works as a decorator (function or TestCase class) or a context manager."""

from __future__ import annotations

from typing import Any

from django.test.utils import TestContextDecorator

from .store import store


class override_dials(TestContextDecorator):  # noqa: N801 - mirrors django's override_settings
    """``@override_dials({'billing.trial_days': 3})`` or ``override_dials(billing__trial_days=3)``."""

    def __init__(self, values: dict[str, Any] | None = None, **kwargs: Any) -> None:
        self.values = {**(values or {}), **{k.replace('__', '.', 1): v for k, v in kwargs.items()}}
        super().__init__()

    def enable(self) -> None:
        store.push_overrides(self.values)

    def disable(self) -> None:
        store.pop_overrides()
