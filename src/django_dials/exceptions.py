from django.core.exceptions import ImproperlyConfigured


class DialsError(Exception):
    """Base error for django-dials."""


class DialsConfigurationError(DialsError, ImproperlyConfigured):
    """The dial schema or package settings are invalid."""


class UnknownDialError(DialsError, KeyError):
    """No dial is registered under the given key."""

    def __str__(self) -> str:
        return self.args[0] if self.args else ''


class DialsDecryptionError(DialsError):
    """An encrypted value cannot be read with the configured keys."""


class DialLockedError(DialsError):
    """The dial is pinned by an environment variable or DIALS_OVERRIDES and cannot be changed at runtime."""
