# Command line

Everything is under `manage.py dials <command>`.

| Command | Does |
|---|---|
| `list [prefix] [--modified] [--json]` | every dial with its value and source; `billing.` limits to one group |
| `get KEY` | one value |
| `set KEY VALUE [--reason R] [--by NAME] [--environment ENV]` | change a value; the audit trail records `NAME` (default `cli`) |
| `reset KEY [--reason R] [--by NAME] [--environment ENV]` | back to the default, or to the global value when only an environment's own value is removed |
| `history [KEY or namespace.] [--limit N]` | the audit trail, newest first |
| `export [--include-secrets]` | overridden values as JSON on stdout |
| `import FILE [--dry-run] [--reason R] [--by NAME]` | apply an export (`-` for stdin); validated as one batch |
| `prune [--yes] [--reason R] [--by NAME]` | delete stored rows whose dial no longer exists, recording each in the audit trail (dry run without `--yes`) |
| `rotate-keys` | re-encrypt with the newest `DIALS_ENCRYPTION_KEYS` entry |
| `from-constance [--output FILE]` | generate a `dials.py` from `CONSTANCE_CONFIG` |
| `import-constance [--source auto\|installed\|table] [--map OLD=group.name] [--prefix P] [--table T] [--dry-run]` | copy stored values from django-constance |

Values on the command line are parsed the way the admin parses text: `true`/`false`, numbers, ISO dates, `1:30:00`
or `P1DT2H` for durations, JSON for lists and dicts, one of the choices for choice dials.

```bash
manage.py dials set site.maintenance true --reason "DB migration" --by ops
manage.py dials set billing.trial_days 7 --environment stage
manage.py dials set site.allowed_domains '["a.com", "b.com"]'
manage.py dials history billing. --limit 10
```

Exit status is non-zero on validation errors, unknown keys, locked dials and unreadable import files.
