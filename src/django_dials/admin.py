"""Admin: a dashboard of groups with search, one page per group, and an audit log with rollback."""

from __future__ import annotations

import json
from typing import Any

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.views.decorators.http import require_POST

from . import encryption
from .conf import dials_settings
from .exceptions import UnknownDialError
from .fields import SECRET_MASK
from .forms import DialGroupForm
from .models import DialChange, DialValue
from .registry import registry
from .store import env_var_name, store


def _can(request: HttpRequest, perm: str | None, fallback: str) -> bool:
    user = request.user
    return bool(user.is_active and user.is_staff and user.has_perm(perm or fallback))


def can_view(request: HttpRequest, group) -> bool:
    return _can(request, group._meta.view_permission, 'django_dials.view_dialvalue') or can_change(request, group)


def can_change(request: HttpRequest, group) -> bool:
    return _can(request, group._meta.change_permission, 'django_dials.change_dialvalue')


def _display_stored(key: str, stored: Any) -> str:
    if stored is None:
        return '—'
    if encryption.is_encrypted(stored):
        return SECRET_MASK
    if not registry.has_dial(key):
        return json.dumps(stored)
    dial = registry.get_dial(key)
    if dial.secret:
        return dial.display('x')
    try:
        return dial.display(dial.deserialize(stored))
    except Exception:  # noqa: BLE001 - history may hold values an older schema accepted
        return json.dumps(stored)


def _visible_changes(request: HttpRequest, qs):
    """Limit audit rows to groups the user may view; rows of removed dials are superuser-only."""
    if request.user.is_superuser:
        return qs
    namespaces = [g._meta.namespace for g in registry.groups() if can_view(request, g)]
    if not namespaces:
        return qs.none()
    from django.db.models import Q

    condition = Q()
    for namespace in namespaces:
        condition |= Q(key__startswith=f'{namespace}.')
    return qs.filter(condition)


@admin.register(DialValue)
class DialsAdmin(admin.ModelAdmin):
    def get_urls(self):
        info = self.opts.app_label, self.opts.model_name
        wrap = self.admin_site.admin_view
        return [
            path('', wrap(self.dashboard_view), name='%s_%s_changelist' % info),  # noqa: UP031 - admin url naming
            path('history/', wrap(self.history_view), name='django_dials_history'),
            path(
                'history/<int:change_id>/rollback/',
                wrap(require_POST(self.rollback_view)),
                name='django_dials_rollback',
            ),
            path('export/', wrap(self.export_view), name='django_dials_export'),
            path('<str:namespace>/', wrap(self.group_view), name='django_dials_group'),
        ]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_module_permission(self, request: HttpRequest) -> bool:
        return any(can_view(request, g) for g in registry.groups())

    def has_view_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return self.has_module_permission(request)

    # -- shared context --------------------------------------------------------------------------------------------

    def _base_context(self, request: HttpRequest, title: str, active: str = '') -> dict[str, Any]:
        keys = [d.key for d in registry.dials()]
        env = dials_settings.ENVIRONMENT
        modified = set(DialValue.objects.filter(key__in=keys, environment__in=['', env]).values_list('key', flat=True))
        nav = []
        for group in registry.groups():
            if not can_view(request, group):
                continue
            group_keys = {d.key for d in group._meta.dials.values()}
            nav.append(
                {
                    'group': group,
                    'meta': group._meta,
                    'url': reverse('admin:django_dials_group', args=[group._meta.namespace]),
                    'count': len(group_keys),
                    'modified': len(group_keys & modified),
                    'active': group._meta.namespace == active,
                }
            )
        return {
            **self.admin_site.each_context(request),
            'opts': self.opts,
            'title': title,
            'is_nav_sidebar_enabled': False,  # the dials sidebar replaces it
            'nav': nav,
            'environment': dials_settings.ENVIRONMENT,
            'scoped': dials_settings.SCOPE_VALUES_BY_ENVIRONMENT,
            'dashboard_url': reverse('admin:django_dials_dialvalue_changelist'),
            'history_url': reverse('admin:django_dials_history'),
            'export_url': reverse('admin:django_dials_export'),
            'can_export': request.user.has_perm('django_dials.export_dialvalue'),
        }

    # -- views -----------------------------------------------------------------------------------------------------

    def dashboard_view(self, request: HttpRequest, extra_context: Any = None) -> HttpResponse:
        if not self.has_module_permission(request):
            raise PermissionDenied
        context = self._base_context(request, 'Dials')
        query = request.GET.get('q', '').strip().lower()
        results = []
        if query:
            visible = [g for g in registry.groups() if can_view(request, g)]
            matches = [
                d
                for g in visible
                for d in g._meta.dials.values()
                if query in ' '.join([d.key, str(d.verbose_name), str(d.help_text), *d.tags]).lower()
            ]
            states = store.describe_many([d.key for d in matches])
            results = [
                {
                    'dial': d,
                    'state': states[d.key],
                    'display': d.display(states[d.key].value),
                    'url': reverse('admin:django_dials_group', args=[d.group._meta.namespace]) + f'#dial-{d.name}',
                }
                for d in matches
            ]
        recent = _visible_changes(request, DialChange.objects.all())[:8]
        context.update(
            {
                'query': request.GET.get('q', ''),
                'results': results,
                'recent': [{'change': c, 'new': _display_stored(c.key, c.new_value)} for c in recent],
            }
        )
        return TemplateResponse(request, 'admin/django_dials/dashboard.html', context)

    def group_view(self, request: HttpRequest, namespace: str) -> HttpResponse:
        try:
            group = registry.get_group(namespace)
        except UnknownDialError:
            raise Http404(f'No dial group {namespace!r}.') from None
        if not can_view(request, group):
            raise PermissionDenied
        editable = can_change(request, group)
        states = store.describe_many(d.key for d in group._meta.dials.values())
        if request.method == 'POST':
            if not editable:
                raise PermissionDenied
            form = DialGroupForm(group, states, request.POST, can_change=editable)
            if form.is_valid():
                changed = form.save(user=request.user)
                if not form.errors:
                    if changed:
                        messages.success(request, f'Saved {len(changed)} change(s) to {group._meta.label}.')
                    else:
                        messages.info(request, 'Nothing changed.')
                    return HttpResponseRedirect(request.path)
        else:
            form = DialGroupForm(group, states, can_change=editable)

        rows = {row['dial'].name: row for row in form.dial_rows()}
        for row in rows.values():
            dial, state = row['dial'], row['state']
            row['default_display'] = dial.display(state.default)
            row['env_var'] = env_var_name(dial)
            row['history_url'] = f'{reverse("admin:django_dials_history")}?key={dial.key}'
        sections = []
        placed: set[str] = set()
        for title, names in group._meta.sections:
            sections.append({'title': title, 'rows': [rows[n] for n in names if n in rows]})
            placed.update(names)
        rest = [row for name, row in rows.items() if name not in placed]
        if rest:
            sections.append({'title': 'Other' if sections else '', 'rows': rest})

        context = self._base_context(request, str(group._meta.label), active=namespace)
        context.update(
            {
                'group': group,
                'meta': group._meta,
                'form': form,
                'sections': sections,
                'editable': editable,
                'media': self.media + form.media,
            }
        )
        return TemplateResponse(request, 'admin/django_dials/group.html', context)

    def history_view(self, request: HttpRequest) -> HttpResponse:
        if not self.has_module_permission(request):
            raise PermissionDenied
        qs = _visible_changes(request, DialChange.objects.all())
        key = request.GET.get('key', '').strip()
        if key:
            qs = qs.filter(key__startswith=key) if key.endswith('.') else qs.filter(key=key)
        user = request.GET.get('user', '').strip()
        if user:
            qs = qs.filter(changed_by_repr__icontains=user)
        page = Paginator(qs, 50).get_page(request.GET.get('page'))
        entries = []
        for change in page:
            group = registry.find_group(change.key.split('.', 1)[0])
            entries.append(
                {
                    'change': change,
                    'old': _display_stored(change.key, change.old_value),
                    'new': _display_stored(change.key, change.new_value),
                    'known': registry.has_dial(change.key),
                    'can_rollback': group is not None and registry.has_dial(change.key) and can_change(request, group),
                    'rollback_url': reverse('admin:django_dials_rollback', args=[change.pk]),
                }
            )
        if key.endswith('.') and (group := registry.find_group(key[:-1])) is not None:
            title = f'History of {group._meta.label}'
        else:
            title = f'History of {key}' if key else 'Change history'
        context = self._base_context(request, title)
        context.update({'entries': entries, 'page': page, 'key': key, 'user_filter': user})
        return TemplateResponse(request, 'admin/django_dials/history.html', context)

    def rollback_view(self, request: HttpRequest, change_id: int) -> HttpResponse:
        try:
            change = DialChange.objects.get(pk=change_id)
            group = registry.get_dial(change.key).group
        except (DialChange.DoesNotExist, UnknownDialError):
            raise Http404 from None
        if not can_change(request, group):
            raise PermissionDenied
        try:
            store.rollback(change_id, user=request.user, reason=request.POST.get('reason', ''), source='admin')
        except Exception as exc:  # noqa: BLE001 - surface validation/lock errors to the admin user
            messages.error(request, f'Rollback failed: {exc}')
        else:
            messages.success(request, f'Rolled {change.key} back to change #{change.pk}.')
        return HttpResponseRedirect(f'{reverse("admin:django_dials_history")}?key={change.key}')

    def export_view(self, request: HttpRequest) -> HttpResponse:
        if not request.user.has_perm('django_dials.export_dialvalue'):
            raise PermissionDenied
        from .transfer import export_values

        namespaces = [g._meta.namespace for g in registry.groups() if can_view(request, g)]
        response = JsonResponse(export_values(namespaces=namespaces), json_dumps_params={'indent': 2})
        response['Content-Disposition'] = 'attachment; filename="dials.json"'
        return response
