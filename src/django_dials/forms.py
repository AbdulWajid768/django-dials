"""Admin form for one dial group: only changed dials are written; secrets left blank are kept."""

from __future__ import annotations

from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction

from .store import DialState, store

RESET_PREFIX = 'reset__'
KEEP_SECRET_HINT = 'Leave blank to keep the current value.'


class DialGroupForm(forms.Form):
    reason = forms.CharField(
        label='Reason for change', required=False, widget=forms.Textarea(attrs={'rows': 2, 'class': 'dials-reason'})
    )

    def __init__(self, group, states: dict[str, DialState], *args: Any, can_change: bool = True, **kwargs: Any):
        self.group, self.states = group, states
        super().__init__(*args, **kwargs)
        reason = self.fields.pop('reason')
        for name, dial in group._meta.dials.items():
            state = states[dial.key]
            field = dial.formfield()
            if dial.secret:
                field.required = False
                field.help_text = f'{field.help_text} {KEEP_SECRET_HINT}'.strip()
            else:
                field.initial = dial.to_form_initial(state.value)
            if state.is_locked or not can_change:
                field.disabled = True
            self.fields[name] = field
            if state.is_modified and not state.is_locked:
                self.fields[RESET_PREFIX + name] = forms.BooleanField(required=False, label='Reset to default')
        reason.required = group._meta.require_reason
        self.fields['reason'] = reason

    def dial_rows(self):
        for name, dial in self.group._meta.dials.items():
            reset = self[RESET_PREFIX + name] if RESET_PREFIX + name in self.fields else None
            yield {'dial': dial, 'field': self[name], 'reset': reset, 'state': self.states[dial.key]}

    def changes(self) -> tuple[dict[str, Any], list[str]]:
        """Return ({key: new_value} to set, [keys] to reset)."""
        to_set, to_reset = {}, []
        for name, dial in self.group._meta.dials.items():
            state = self.states[dial.key]
            if state.is_locked:
                continue
            if self.cleaned_data.get(RESET_PREFIX + name):
                to_reset.append(dial.key)
                continue
            value = self.cleaned_data.get(name)
            if dial.secret and value in (None, ''):
                continue
            try:
                value = dial.clean(value)
            except ValidationError as exc:
                self.add_error(name, exc)
                continue
            if value != state.value:
                to_set[dial.key] = value
        return to_set, to_reset

    def save(self, *, user: Any) -> list[str]:
        to_set, to_reset = self.changes()
        if self.errors:
            return []
        reason = self.cleaned_data.get('reason', '')
        changed = []
        try:
            with transaction.atomic():
                if to_set:
                    changed += store.set_many(to_set, user=user, reason=reason, source='admin')
                if to_reset:
                    changed += store.reset_many(to_reset, user=user, reason=reason, source='admin')
        except ValidationError as exc:
            if hasattr(exc, 'error_dict'):
                for key, errors in exc.error_dict.items():
                    name = key.split('.', 1)[-1]
                    self.add_error(name if name in self.fields else None, errors)
            else:
                self.add_error(None, exc)
            return []
        return changed
