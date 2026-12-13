# The admin

django-dials registers under **Dials** in the Django admin, at `/admin/django_dials/dialvalue/`.

## Dashboard

One card per group with its icon, label, description, the number of dials and how many differ from their default.
A search box matches keys, labels, help text and tags across every group. Recent changes are listed underneath.

## Group page

One page per group, split into the `Meta.sections` you declared. Each dial shows:

- its label, key and type, and the help text;
- a status badge: **Default**, **`prod` default**, **Modified**, **Locked**, **Encrypted**, **Deprecated** or
  **Unreadable**;
- the default value and, when modified, who changed it and when;
- a **Reset to default** checkbox when modified;
- a link to its history.

Saving writes only the dials whose value changed, in one transaction, with one reason for the batch. A group with
`require_reason = True` refuses an empty reason.

If someone else saved a dial between your page load and your submit, the form comes back with *"Changed by bob since
you opened this page; reload to see the current value"* and nothing is written. The page always reads the database,
so it is never stale.

Secrets render as a blank password field. Leave it blank to keep the stored value; type to replace it.

## History

**Change history** lists every change with old and new values, who, when, the source (admin, cli, code, import,
compat) and the reason. Filter by key, group or user. **Restore** writes the value a past change set, recorded as a
rollback. Encrypted values are masked, including those of dials that no longer exist.

## Export

**Export** downloads the overridden values of the groups you may view as JSON, without secrets. Pair it with
`manage.py dials import` to promote configuration between environments.

## Permissions

By default the `django_dials` model permissions apply:

| Permission | Allows |
|---|---|
| `django_dials.view_dialvalue` | the dashboard, every group page (read-only), history |
| `django_dials.change_dialvalue` | saving and resetting |
| `django_dials.export_dialvalue` | the export |

A group may name its own permissions instead:

```python
class Meta:
    view_permission = 'billing.view_billing_dials'
    change_permission = 'billing.change_billing_dials'
```

Users without the view permission do not see the group on the dashboard, in search, in history or in the export.
Users with view but not change see a read-only page. Superusers see everything.
