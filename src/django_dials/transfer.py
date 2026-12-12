"""Export/import stored dials as JSON (for promoting configuration between environments)."""

from __future__ import annotations

from typing import Any

from . import __version__
from .conf import dials_settings
from .models import DialValue
from .registry import registry
from .store import store


def export_values(
    *, include_secrets: bool = False, environment: str | None = None, namespaces: list[str] | None = None
) -> dict[str, Any]:
    """Overridden (non-default) values as plain JSON. Secrets are skipped unless asked for."""
    env = dials_settings.ENVIRONMENT if environment is None else environment
    rows = DialValue.objects.filter(environment__in=['', env]).order_by('key', 'environment')
    values: dict[str, Any] = {}
    skipped: list[str] = []
    for row in rows:
        if not registry.has_dial(row.key):
            continue
        dial = registry.get_dial(row.key)
        if namespaces is not None and dial.group._meta.namespace not in namespaces:
            continue
        if dial.secret and not include_secrets:
            skipped.append(row.key)
            continue
        try:
            value = store._decode(dial, row.value)
        except Exception as exc:  # noqa: BLE001 - leave an unreadable row out rather than fail the whole export
            skipped.append(f'{row.key} (unreadable: {exc})')
            continue
        values[row.key] = None if value is None else dial.serialize(value)
    return {
        'format': 'django-dials',
        'version': __version__,
        'environment': env,
        'values': values,
        'skipped_secrets': sorted(set(skipped)),
    }


def import_values(
    data: dict[str, Any],
    *,
    user: Any = None,
    reason: str = 'Import',
    dry_run: bool = False,
    environment: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Validate and apply an export. Returns ({key: value} to apply, [unknown keys])."""
    values = data.get('values', data)
    unknown = [k for k in values if not registry.has_dial(k)]
    known = {k: v for k, v in values.items() if registry.has_dial(k)}
    cleaned = {
        k: registry.get_dial(k).clean(registry.get_dial(k).deserialize(v) if v is not None else None)
        for k, v in known.items()
    }
    if not dry_run and cleaned:
        store.set_many(cleaned, user=user, reason=reason, source='import', environment=environment, _action='import')
    return cleaned, unknown
