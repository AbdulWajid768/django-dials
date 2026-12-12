"""Encryption at rest for dials declared with ``encrypted=True`` (Fernet, with key rotation)."""

from __future__ import annotations

import base64
import hashlib
import json
from functools import lru_cache
from typing import Any

from django.conf import settings

from .conf import dials_settings
from .exceptions import DialsConfigurationError

ENCRYPTED_MARKER = '$dials_enc'


def is_available() -> bool:
    try:
        import cryptography  # noqa: F401
    except ImportError:
        return False
    return True


def _derive_key(secret: str) -> bytes:
    digest = hashlib.sha256(f'django-dials:{secret}'.encode()).digest()
    return base64.urlsafe_b64encode(digest)


@lru_cache(maxsize=4)
def _fernet(keys: tuple[str, ...], secret_keys: tuple[str, ...]):
    try:
        from cryptography.fernet import Fernet, MultiFernet
    except ImportError as exc:
        raise DialsConfigurationError('Encrypted dials need `pip install django-dials[encryption]`.') from exc
    raw_keys = [k.encode() if isinstance(k, str) else k for k in keys] or [_derive_key(s) for s in secret_keys]
    return MultiFernet([Fernet(k) for k in raw_keys])


def get_fernet():
    fallbacks = tuple(getattr(settings, 'SECRET_KEY_FALLBACKS', ()) or ())
    return _fernet(tuple(dials_settings.ENCRYPTION_KEYS), (settings.SECRET_KEY, *fallbacks))


def uses_derived_key() -> bool:
    return not dials_settings.ENCRYPTION_KEYS


def encrypt(value: Any) -> dict[str, str]:
    token = get_fernet().encrypt(json.dumps(value).encode())
    return {ENCRYPTED_MARKER: token.decode()}


def is_encrypted(stored: Any) -> bool:
    return isinstance(stored, dict) and set(stored) == {ENCRYPTED_MARKER}


def decrypt(stored: dict[str, str]) -> Any:
    return json.loads(get_fernet().decrypt(stored[ENCRYPTED_MARKER].encode()))


def rotate(stored: dict[str, str]) -> dict[str, str]:
    """Re-encrypt a token with the newest key."""
    return {ENCRYPTED_MARKER: get_fernet().rotate(stored[ENCRYPTED_MARKER].encode()).decode()}
