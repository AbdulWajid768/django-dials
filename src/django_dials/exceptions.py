from django.core.exceptions import ImproperlyConfigured


class DialsError(Exception):
    """Base error for django-dials."""


class DialsConfigurationError(DialsError, ImproperlyConfigured):
    """The dial schema or package settings are invalid."""


class UnknownDialError(DialsError, KeyError):
    """No dial is registered under the given key."""


class DialLockedError(DialsError):
    """The dial is pinned by an environment variable or DIALS_OVERRIDES and cannot be changed at runtime."""
