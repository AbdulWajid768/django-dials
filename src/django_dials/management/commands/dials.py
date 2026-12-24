"""``manage.py dials <list|get|set|reset|history|export|import|prune|rotate-keys|from-constance|import-constance>``."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction

from django_dials import encryption
from django_dials.exceptions import DialLockedError, UnknownDialError
from django_dials.fields import same_value
from django_dials.models import DialChange, DialValue
from django_dials.registry import registry
from django_dials.store import store
from django_dials.transfer import export_values, import_values


class Command(BaseCommand):
    help = 'Inspect and change runtime dials.'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='action', required=True)

        p = sub.add_parser('list', help='List dials with their current value and source.')
        p.add_argument('prefix', nargs='?', default='', help='Only keys starting with this (e.g. "billing.").')
        p.add_argument('--modified', action='store_true', help='Only dials changed from their default.')
        p.add_argument('--json', action='store_true')

        p = sub.add_parser('get', help='Print one dial value.')
        p.add_argument('key')

        for name, helptext in (('set', 'Set a dial (value parsed like an env var).'), ('reset', 'Reset to default.')):
            p = sub.add_parser(name, help=helptext)
            p.add_argument('key')
            if name == 'set':
                p.add_argument('value')
            p.add_argument('--reason', default='')
            p.add_argument('--by', default='cli', help='Name recorded in the audit trail.')
            p.add_argument('--environment', default=None, help='Store for this environment only.')

        p = sub.add_parser('history', help='Show the audit trail.')
        p.add_argument('key', nargs='?', default='')
        p.add_argument('--limit', type=int, default=20)

        p = sub.add_parser('export', help='Write overridden values as JSON to stdout.')
        p.add_argument('--include-secrets', action='store_true', help='Include decrypted secrets (handle with care).')

        p = sub.add_parser('import', help='Apply a JSON export.')
        p.add_argument('file', help='Path, or - for stdin.')
        p.add_argument('--dry-run', action='store_true')
        p.add_argument('--reason', default='Import')
        p.add_argument('--by', default='cli')

        p = sub.add_parser('prune', help='Delete stored values whose dial no longer exists.')
        p.add_argument('--yes', action='store_true', help='Actually delete (default is a dry run).')
        p.add_argument('--reason', default='Pruned: the dial no longer exists')
        p.add_argument('--by', default='cli', help='Name recorded in the audit trail.')

        sub.add_parser('rotate-keys', help='Re-encrypt encrypted values with the newest DIALS_ENCRYPTION_KEYS key.')

        p = sub.add_parser('from-constance', help='Print a dials.py generated from CONSTANCE_CONFIG.')
        p.add_argument('--output', '-o', default='-', help='Write to this file instead of stdout.')

        p = sub.add_parser('import-constance', help='Copy stored values from django-constance.')
        p.add_argument(
            '--source',
            choices=['auto', 'installed', 'table'],
            default='auto',
            help="'installed' reads through the constance package (any backend); 'table' reads the database "
            'backend table directly, for when constance is already uninstalled. Default: installed if available.',
        )
        p.add_argument(
            '--map',
            action='append',
            default=[],
            metavar='CONSTANCE_KEY=dial.key',
            help='Explicit mapping; by default CONSTANCE_KEY maps to the dial whose name matches it.',
        )
        p.add_argument('--prefix', default='', help='Your CONSTANCE_DATABASE_PREFIX, stripped from stored keys.')
        p.add_argument('--table', default='constance_constance', help='Database backend table name.')
        p.add_argument('--dry-run', action='store_true')

    def handle(self, *args, action: str, **options):
        handler = getattr(self, f'do_{action.replace("-", "_")}')
        try:
            handler(**options)
        except (UnknownDialError, DialLockedError) as exc:
            raise CommandError(str(exc)) from exc
        except ValidationError as exc:
            raise CommandError('; '.join(exc.messages)) from exc

    def do_list(self, prefix: str, modified: bool, json: bool, **_):
        keys = [k for k in (d.key for d in registry.dials()) if k.startswith(prefix)]
        states = store.describe_many(keys)
        rows = [s for s in states.values() if not modified or s.is_modified]
        if json:
            self.stdout.write(
                _dumps(
                    {
                        s.dial.key: {
                            'value': s.dial.display(s.value) if s.dial.secret else _jsonable(s.dial, s.value),
                            'source': s.source,
                            'updated_by': s.updated_by,
                            'updated_at': s.updated_at,
                        }
                        for s in rows
                    }
                )
            )
            return
        width = max((len(s.dial.key) for s in rows), default=10)
        for s in rows:
            marker = self.style.WARNING('*') if s.is_modified else ' '
            self.stdout.write(f'{marker} {s.dial.key:<{width}}  {s.dial.display(s.value):<30}  {s.source}')

    def do_get(self, key: str, **_):
        dial = registry.get_dial(key)
        value = store.get(key)
        self.stdout.write(dial.display(value) if dial.secret else _dumps(_jsonable(dial, value)))

    def do_set(self, key: str, value: str, reason: str, by: str, environment: str | None, **_):
        dial = registry.get_dial(key)
        changed = store.set_many(
            {key: dial.parse_string(value)}, user=by, reason=reason, source='cli', environment=environment
        )
        self.stdout.write(self.style.SUCCESS(f'{key} updated.') if changed else f'{key} unchanged.')

    def do_reset(self, key: str, reason: str, by: str, environment: str | None, **_):
        registry.get_dial(key)
        done = store.reset(key, user=by, reason=reason, source='cli', environment=environment)
        state = store.describe(key, environment=environment)
        if state.source == 'database':  # a global row shows through once an environment's own row is gone
            text = f'{key} reset; ' if done else f'{key} has no value of its own to reset; '
            self.stdout.write(f'{text}the global value {state.dial.display(state.value)} applies.')
        else:
            self.stdout.write(self.style.SUCCESS(f'{key} reset to default.') if done else f'{key} was already default.')

    def do_history(self, key: str, limit: int, **_):
        qs = DialChange.objects.all()
        if key:
            qs = qs.filter(key__startswith=key) if key.endswith('.') else qs.filter(key=key)
        for c in qs[:limit]:
            who = c.changed_by_repr or 'system'
            new = 'default' if c.action == 'reset' else _short(c.key, c.new_value)
            self.stdout.write(
                f'{c.changed_at:%Y-%m-%d %H:%M:%S}  {c.key}  {_short(c.key, c.old_value)} -> {new}  '
                f'by {who} via {c.source}{f"  ({c.reason})" if c.reason else ""}'
            )

    def do_export(self, include_secrets: bool, **_):
        self.stdout.write(_dumps(export_values(include_secrets=include_secrets)))

    def do_import(self, file: str, dry_run: bool, reason: str, by: str, **_):
        try:
            data = json.loads(sys.stdin.read() if file == '-' else Path(file).read_text(encoding='utf-8'))
        except OSError as exc:
            raise CommandError(f'Could not read {file}: {exc.strerror or exc}') from exc
        except ValueError as exc:  # malformed JSON or not UTF-8
            raise CommandError(f'{file} is not valid JSON: {exc}') from exc
        if not isinstance(data, dict) or not isinstance(data.get('values', data), dict):
            raise CommandError(f'{file} is not a dials export: expected an object of dial values.')
        cleaned, unknown = import_values(data, user=by, reason=reason, dry_run=dry_run)
        for key in unknown:
            self.stderr.write(self.style.WARNING(f'Skipped unknown dial {key}'))
        verb = 'Would apply' if dry_run else 'Applied'
        self.stdout.write(self.style.SUCCESS(f'{verb} {len(cleaned)} value(s).'))

    def do_prune(self, yes: bool, reason: str, by: str, **_):
        orphans = DialValue.objects.exclude(key__in=registry.keys())
        keys = sorted(set(orphans.values_list('key', flat=True)))
        for key in keys:
            self.stdout.write(f'{"Deleting" if yes else "Would delete"} {key}')
        if yes and keys:
            with transaction.atomic():
                for row in orphans.select_for_update():
                    store.delete_row(row, user=by, reason=reason, source='cli')
                transaction.on_commit(store.invalidate)
        if not keys:
            self.stdout.write('No orphaned values.')

    def do_rotate_keys(self, **_):
        count = history = 0
        with transaction.atomic():
            for row in DialValue.objects.select_for_update():
                if encryption.is_encrypted(row.value):
                    row.value = encryption.rotate(row.value)
                    row.save(update_fields=['value'])
                    count += 1
            transaction.on_commit(store.invalidate)
        # History is append-only and may be large: rotate it in short transactions after the live values.
        for change in DialChange.objects.order_by('pk').iterator(chunk_size=500):
            fields = [f for f in ('old_value', 'new_value') if encryption.is_encrypted(getattr(change, f))]
            if not fields:
                continue
            for field in fields:
                setattr(change, field, encryption.rotate(getattr(change, field)))
            change.save(update_fields=fields)
            history += 1
        self.stdout.write(self.style.SUCCESS(f'Re-encrypted {count} value(s) and {history} history row(s).'))

    def do_from_constance(self, output: str, **_):
        from django.conf import settings

        from django_dials.compat.constance import generate_dials_module

        config = getattr(settings, 'CONSTANCE_CONFIG', None)
        if not config:
            raise CommandError('CONSTANCE_CONFIG is empty or missing from settings.')
        source = generate_dials_module(
            config,
            getattr(settings, 'CONSTANCE_CONFIG_FIELDSETS', None),
            getattr(settings, 'CONSTANCE_ADDITIONAL_FIELDS', None),
        )
        if output == '-':
            self.stdout.write(source)
        else:
            with open(output, 'w', encoding='utf-8') as fh:
                fh.write(source)
            self.stdout.write(self.style.SUCCESS(f'Wrote {output}; review the TODO comments before using it.'))

    def do_import_constance(self, map: list[str], prefix: str, table: str, source: str, dry_run: bool, **_):
        from django_dials.compat.constance import dial_name, keys_by_name

        mapping = dict(m.split('=', 1) for m in map)
        by_name = keys_by_name()
        if source == 'auto':
            source = 'installed' if _constance_installed() else 'table'
        self.stdout.write(
            f'Reading constance values via {"the installed package" if source == "installed" else table}.'
        )
        raw_values = self._read_constance_installed() if source == 'installed' else self._read_constance_table(table)
        values: dict[str, Any] = {}
        for stored_key, raw in raw_values.items():
            ckey = stored_key[len(prefix) :] if prefix and stored_key.startswith(prefix) else stored_key
            key = mapping.get(ckey)
            if key is None:
                candidates = by_name.get(ckey.lower()) or by_name.get(dial_name(ckey)) or []
                if len(candidates) > 1:
                    joined = ', '.join(candidates)
                    self.stderr.write(self.style.WARNING(f'Constance key {ckey} matches {joined}; use --map {ckey}=…'))
                    continue
                key = candidates[0] if candidates else None
            if key is None:
                self.stderr.write(self.style.WARNING(f'No dial for constance key {ckey}; use --map {ckey}=group.name'))
                continue
            value = raw if source == 'installed' else _decode_constance(raw)
            dial = registry.get_dial(key)
            try:
                if same_value(dial.clean(value), dial.get_default()):
                    continue  # defaults stay in code
            except Exception:  # noqa: BLE001 - let set_many report the validation error
                pass
            values[key] = value
        for key, value in values.items():
            shown = registry.get_dial(key).display('x') if registry.get_dial(key).secret else repr(value)
            self.stdout.write(f'{key} = {shown}')
        if not dry_run and values:
            store.set_many(
                values,
                user='import-constance',
                reason='Imported from django-constance',
                source='import',
                _action='import',
            )
        self.stdout.write(self.style.SUCCESS(f'{"Would import" if dry_run else "Imported"} {len(values)} value(s).'))

    def _read_constance_installed(self) -> dict[str, Any]:
        """Read through constance itself, so every backend (database, Redis, memory) and its codec are handled."""
        try:
            from constance import config
            from constance import settings as constance_settings
        except ImportError as exc:
            raise CommandError('django-constance is not installed; use --source table.') from exc
        return {key: getattr(config, key) for key in constance_settings.CONFIG}

    def _read_constance_table(self, table: str) -> dict[str, Any]:
        from django.db import connection

        quoted = connection.ops.quote_name(table)
        with connection.cursor() as cursor:
            try:
                with transaction.atomic():
                    cursor.execute(f'SELECT {connection.ops.quote_name("key")}, value FROM {quoted}')  # noqa: S608
                    rows = cursor.fetchall()
            except Exception as exc:  # noqa: BLE001
                raise CommandError(f'Could not read the {table} table: {exc}') from exc
        return dict(rows)


def _constance_installed() -> bool:
    """True when constance is importable *and* still configured, so its config object can actually be read."""
    from django.apps import apps
    from django.conf import settings

    try:
        import constance  # noqa: F401
    except ImportError:
        return False
    return apps.is_installed('constance') and bool(getattr(settings, 'CONSTANCE_CONFIG', None))


def _decode_constance(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    # constance >= 4 wraps every value: {"__type__": "default" | "decimal" | "datetime" | ..., "__value__": ...}
    if isinstance(data, dict) and set(data) == {'__type__', '__value__'}:
        return data['__value__']
    return data


def _jsonable(dial, value: Any) -> Any:
    return None if value is None else dial.serialize(value)


def _short(key: str, stored: Any) -> str:
    if stored is None:
        return '—'
    if encryption.is_encrypted(stored) or (registry.has_dial(key) and registry.get_dial(key).secret):
        return '••••'
    text = json.dumps(stored, cls=DjangoJSONEncoder)
    return text if len(text) <= 60 else f'{text[:57]}...'


def _dumps(data: Any) -> str:
    return json.dumps(data, indent=2, cls=DjangoJSONEncoder, ensure_ascii=False)
